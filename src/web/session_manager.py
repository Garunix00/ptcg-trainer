from __future__ import annotations

import random
import re
import sys
import threading
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.ai.baseline_agent import BaselineAgent
from src.ai.master_agent import MasterAgent
from src.coach.expert_knowledge import ExpertKnowledgeBase
from src.coach.live_coach import (
    _card_printed_stats,
    analyze_live_coach_with_search,
    analyze_live_position,
    build_postgame_review,
    grade_move_equity,
    strip_odds_from_coach_payload,
)
from src.deck_io.storage import list_confirmed_decks, load_confirmed_deck, save_game_replay
from src.engine_adapter.determinizer import action_signature
from src.engine_adapter.match_adapter import (
    BestOfThreeMatch,
    EngineSession,
    PLAYABLE_DECKS,
    load_config_deck_lines,
    resolve_deck_key_from_name,
)
from src.web.card_art import count_cached_images, resolve_card_image_url
from ptcg.core.enums import PlayerId, PokemonPosition


def _counts_from_deck_lines(lines: list[str]) -> dict[str, int]:
    """Parse ptcg-engine deck lines ('4 Dreepy TWM 128') into {card_name: qty} counts."""
    counts: dict[str, int] = {}
    for line in lines:
        parts = str(line).strip().split()
        if len(parts) < 2:
            continue
        try:
            qty = int(parts[0])
        except ValueError:
            continue
        if len(parts) >= 4:
            name = " ".join(parts[1:-2])
        else:
            name = " ".join(parts[1:])
        if name:
            counts[name] = counts.get(name, 0) + qty
    return counts


def _resolve_deck_source(deck_key: str) -> tuple[list[str], dict[str, int], dict[str, str]]:
    """Load deck lines, card counts, and metadata for either a built-in or custom confirmed deck."""
    if deck_key in PLAYABLE_DECKS:
        lines, counts = load_config_deck_lines(deck_key)
        return lines, counts, PLAYABLE_DECKS[deck_key]
    if deck_key.startswith("custom:"):
        filename = deck_key.split(":", 1)[1]
        try:
            lines, counts, meta = load_confirmed_deck(filename)
        except FileNotFoundError as exc:
            raise ValueError(f"Unknown custom deck: {deck_key}") from exc
        return lines, counts, meta
    raise ValueError(f"Unknown deck: {deck_key}")


def _extract_coin_flips(
    events: list[str],
    turn_num: int,
    actor_tag: str,
    context_label: str = "",
    seq: int = 1,
) -> dict[str, Any] | None:
    """Extract coin flip outcomes from ptcg-engine auto_executed events."""
    if not events:
        return None

    results: list[str] = []
    for ev in events:
        m = re.search(r"coin\s+flip:\s*(heads|tails)", str(ev), flags=re.IGNORECASE)
        if m:
            results.append(m.group(1).upper())

    if not results:
        for ev in events:
            low = str(ev).lower()
            if "coin" in low or "flipped" in low:
                for m in re.finditer(r"\b(heads|tails)\b", low):
                    results.append(m.group(1).upper())

    if not results:
        return None

    heads = results.count("HEADS")
    tails = results.count("TAILS")
    if len(results) == 1:
        summary = results[0]
    elif heads > 0 and tails > 0:
        summary = f"{heads} HEADS · {tails} TAILS"
    elif heads > 0:
        summary = f"{heads} HEADS"
    else:
        summary = f"{tails} TAILS"

    friendly_notes = [
        str(ev).strip()
        for ev in events
        if not re.match(r"^\s*coin\s+flip:\s*(heads|tails)\.?\s*$", str(ev), flags=re.IGNORECASE)
        and (
            "opening coin flip" in str(ev).lower()
            or "confusion:" in str(ev).lower()
            or "goes first" in str(ev).lower()
            or "will go first" in str(ev).lower()
            or "flipped" in str(ev).lower()
            or "checkup" in str(ev).lower()
        )
    ]
    if friendly_notes:
        detail = " | ".join(friendly_notes)
    elif context_label:
        detail = f"{context_label}: {', '.join(results)}"
    else:
        detail = ", ".join(results)

    return {
        "id": seq,
        "turn": int(turn_num),
        "actor": actor_tag,
        "results": results,
        "heads": heads,
        "tails": tails,
        "summary": summary,
        "text": detail,
    }


def _action_category(action: Any, is_choosing: bool) -> str:
    if is_choosing:
        return "choice"
    cls = type(action).__name__
    if cls == "AttackAction":
        return "attack"
    if cls == "UseAbilityAction":
        return "ability"
    if cls in ("PlayPokemonAction", "EvolvePokemonAction"):
        return "pokemon"
    if cls in ("AttachEnergyAction", "UseToolAction"):
        return "attach"
    if cls in ("UseItemAction", "UseSupporterAction", "PutStadiumAction"):
        return "trainer"
    if cls == "RetreatAction":
        return "retreat"
    if cls == "PassTurn":
        return "pass"
    return "other"


def _format_target_tag(target: Any, owner_bench: list[Any] | None = None) -> str:
    pos = getattr(target, "position", None)
    hp = getattr(target, "hp", None)
    idx = getattr(target, "index", None)
    if pos == PokemonPosition.BENCH and owner_bench:
        for slot_num, mon in enumerate(owner_bench, 1):
            if mon is target:
                idx = slot_num
                break
    parts: list[str] = []
    if pos == PokemonPosition.ACTIVE:
        parts.append("Active")
    elif pos == PokemonPosition.BENCH:
        parts.append(f"Bench #{idx}" if idx else "Bench")
    if hp is not None:
        parts.append(f"{hp} HP")
    e_list = getattr(target, "energy", None) or []
    if e_list:
        e_str = "/".join(getattr(e, "name", str(e))[:3].upper() for e in e_list)
        parts.append(e_str)
    return f" ({', '.join(parts)})" if parts else ""


def _enrich_pokemon(mon: dict[str, Any]) -> dict[str, Any]:
    printed_hp, prizes, stage = _card_printed_stats(mon)
    max_hp = int(mon.get("max_hp", printed_hp))
    cur_hp = int(mon.get("hp", max_hp))
    return {
        "name": mon.get("name", "Pokemon"),
        "set_name": mon.get("set_name", ""),
        "number": mon.get("number", ""),
        "hp": cur_hp,
        "max_hp": max_hp,
        "damage": max(0, max_hp - cur_hp),
        "prizes": prizes,
        "stage": stage,
        "energy": list(mon.get("energy", [])),
        "tool": list(mon.get("tool", [])),
        "evolved": list(mon.get("evolved", [])),
        "conditions": list(mon.get("conditions", [])),
        "retreat_locked": bool(mon.get("retreat_locked", False)),
        "image_url": resolve_card_image_url(
            str(mon.get("name", "")),
            str(mon.get("set_name", "")),
            str(mon.get("number", "")),
        ),
    }


def _enrich_card(card: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": card.get("name", "Card"),
        "set_name": card.get("set_name", ""),
        "number": card.get("number", ""),
        "image_url": resolve_card_image_url(
            str(card.get("name", "")),
            str(card.get("set_name", "")),
            str(card.get("number", "")),
        ),
    }


class WebMatchManager:
    """In-memory single-user match controller for the local FastAPI UI."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.match: BestOfThreeMatch | None = None
        self.session: EngineSession | None = None
        self.ai: Any = None
        self.coach_ai: BaselineAgent | None = None
        self.coach_master: MasterAgent | None = None
        self.coach_grader: MasterAgent | None = None
        self.human_id: PlayerId = PlayerId.PLAYER1

        self.player_deck_key: str = "mega_lucario_hariyama_las_vegas"
        self.opp_deck_key: str = "dragapult_ex_las_vegas"
        self.player_counts: dict[str, int] = {}
        self.opp_counts: dict[str, int] = {}
        self.player_lines: list[str] = []
        self.opp_lines: list[str] = []
        self.your_archetype_label: str = PLAYABLE_DECKS[self.player_deck_key]["archetype"]
        self.mode: str = "coaching"
        self.ai_level: str = "strong"
        self.bo3: bool = False
        self.hide_odds: bool = False
        self.active_format_id: str = "standard_2026_27"

        self.event_log: list[dict[str, str]] = []
        self.last_coach_note: str | None = None
        self.pre_move_advice: dict[str, Any] | None = None
        self.recorded_outcome: str | None = None
        self.last_played_trainer: dict[str, Any] | None = None
        self.last_coin_flip: dict[str, Any] | None = None
        self._coin_flip_seq: int = 0
        self.opp_archetype_label: str = PLAYABLE_DECKS[self.opp_deck_key]["archetype"]

        self.decision_reviews: list[dict[str, Any]] = []
        self.last_move_review: dict[str, Any] | None = None
        self._cached_coach_key: tuple[int, int, str] | None = None
        self._cached_coach_search: dict[str, Any] | None = None

    def get_meta(self) -> dict[str, Any]:
        with self._lock:
            return {
                "decks": list(PLAYABLE_DECKS.values()),
                "custom_decks": list_confirmed_decks(),
                "modes": ["coaching", "regular"],
                "ai_levels": ["master", "strong", "basic", "random"],
                "cached_images": count_cached_images(),
            }

    def _build_agents(self, actual_seed: int, d1_lines: list[str], d2_lines: list[str], ai_level: str) -> None:
        self.player_lines = list(d1_lines)
        self.opp_lines = list(d2_lines)
        if ai_level == "master":
            self.ai = MasterAgent(
                self_deck_lines=d2_lines,
                opp_deck_lines=d1_lines,
                seed=actual_seed + 17,
                time_budget_seconds=0.85,
                max_determinizations=4,
            )
        else:
            self.ai = BaselineAgent(level=ai_level, seed=actual_seed + 17)
        self.coach_ai = BaselineAgent(level="strong", seed=actual_seed + 99)
        self.coach_master = MasterAgent(
            self_deck_lines=d1_lines,
            opp_deck_lines=d2_lines,
            seed=actual_seed + 99,
            time_budget_seconds=2.5,
            max_determinizations=4,
        )
        self.coach_grader = MasterAgent(
            self_deck_lines=d1_lines,
            opp_deck_lines=d2_lines,
            seed=actual_seed + 199,
            time_budget_seconds=0.35,
            max_determinizations=2,
        )

    def start_match(
        self,
        player_deck: str = "mega_lucario_hariyama_las_vegas",
        opp_deck: str = "dragapult_ex_las_vegas",
        mode: str = "coaching",
        ai_level: str = "strong",
        bo3: bool = False,
        hide_odds: bool = False,
        seed: int | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            try:
                d1_lines, d1_counts, d1_meta = _resolve_deck_source(player_deck)
            except ValueError as exc:
                raise ValueError(f"Unknown player_deck: {player_deck}") from exc
            try:
                d2_lines, d2_counts, d2_meta = _resolve_deck_source(opp_deck)
            except ValueError as exc:
                raise ValueError(f"Unknown opp_deck: {opp_deck}") from exc
            if mode not in ("coaching", "regular"):
                raise ValueError(f"Unknown mode: {mode}")
            if ai_level not in ("random", "basic", "strong", "master"):
                raise ValueError(f"Unknown ai_level: {ai_level}")

            actual_seed = int(seed) if seed is not None else random.randint(1000, 999999)

            self.player_deck_key = player_deck
            self.opp_deck_key = opp_deck
            self.player_counts = d1_counts
            self.opp_counts = d2_counts
            self.your_archetype_label = d1_meta.get("archetype", d1_meta.get("label", player_deck))
            self.opp_archetype_label = d2_meta["archetype"]
            self.mode = mode
            self.ai_level = ai_level
            self.bo3 = bool(bo3)
            self.hide_odds = bool(hide_odds)

            d1_name = d1_meta["label"]
            d2_name = d2_meta["label"]

            if self.session is not None:
                self.session.close()

            self.match = BestOfThreeMatch(
                deck1_lines=d1_lines,
                deck2_lines=d2_lines,
                base_seed=actual_seed,
                mode=mode,
                deck1_name=d1_name,
                deck2_name=d2_name,
            )
            self._build_agents(actual_seed, d1_lines, d2_lines, ai_level)
            self._begin_next_game()
            return self.build_state_payload()

    def _clear_coach_caches(self) -> None:
        self.last_coach_note = None
        self.pre_move_advice = None
        self._cached_coach_key = None
        self._cached_coach_search = None

    def _begin_next_game(self) -> None:
        if self.match is None:
            raise RuntimeError("No active match.")
        if self.session is not None:
            self.session.close()
        self.session = self.match.start_next_game()
        if isinstance(self.ai, MasterAgent):
            self.ai.clear_plan_cache()
        self.recorded_outcome = None
        self._clear_coach_caches()
        self.decision_reviews = []
        self.last_move_review = None
        self.last_played_trainer = None
        self.last_coin_flip = None
        self.event_log = [
            {
                "actor": "SYS",
                "text": (
                    f"Game {self.match.game_number} started (seed {self.session.seed}): "
                    f"{self.match.deck1_name} (You) vs {self.match.deck2_name} (AI:{self.ai_level})"
                ),
            }
        ]
        self._consume_auto_events("SYS", "Game Start")
        self._auto_advance_ai()

    def start_next_bo3_game(self) -> dict[str, Any]:
        with self._lock:
            if self.match is None or self.session is None:
                raise RuntimeError("No active match.")
            if not self.bo3:
                raise ValueError("Not in Best-of-Three mode.")
            if not self.session.done:
                raise ValueError("Current game is still in progress.")
            if self.match.is_match_over:
                raise ValueError(f"Bo3 match is already complete ({self.match.match_winner}).")
            self._begin_next_game()
            return self.build_state_payload()

    def _record_outcome_if_done(self) -> None:
        if self.match is None or self.session is None:
            return
        if not self.session.done or self.recorded_outcome is not None:
            return
        self.match.record_game_result(self.session)
        if self.session.winner == PlayerId.PLAYER1:
            self.recorded_outcome = "p1"
            win_text = f"You won Game {self.match.game_number} ({self.match.deck1_name})!"
        elif self.session.winner == PlayerId.PLAYER2:
            self.recorded_outcome = "p2"
            win_text = f"AI won Game {self.match.game_number} ({self.match.deck2_name})."
        else:
            self.recorded_outcome = "tie"
            win_text = f"Game {self.match.game_number} ended in a draw by time."
        self.event_log.append({"actor": "SYS", "text": win_text})

    def _revert_recorded_outcome_if_any(self) -> None:
        if self.match is None or self.recorded_outcome is None:
            return
        if self.recorded_outcome == "p1" and self.match.p1_wins > 0:
            self.match.p1_wins -= 1
        elif self.recorded_outcome == "p2" and self.match.p2_wins > 0:
            self.match.p2_wins -= 1
        elif self.recorded_outcome == "tie" and self.match.ties > 0:
            self.match.ties -= 1
        self.recorded_outcome = None

    def _record_trainer_play(self, actor_tag: str, action: Any, label: str) -> None:
        cls_name = type(action).__name__
        if cls_name not in ("UseItemAction", "UseSupporterAction"):
            return
        card = getattr(action, "card", None) or getattr(action, "source", None)
        name = str(getattr(card, "name", "") or "")
        if not name and "[" in label and "]" in label:
            name = label.split("[", 1)[1].split("]", 1)[0]
        set_code = str(getattr(card, "set_name", "") or getattr(card, "set", "") or "")
        number = str(getattr(card, "number", "") or "")
        turn_num = int(getattr(self.session.env.gamestate, "turn_number", 0)) if self.session else 0
        self.last_played_trainer = {
            "actor": actor_tag,
            "kind": "Supporter" if cls_name == "UseSupporterAction" else "Item",
            "name": name or label,
            "set_name": set_code,
            "number": number,
            "turn": turn_num,
            "image_url": resolve_card_image_url(name, set_code, number),
        }

    def _consume_auto_events(self, actor_tag: str, context_label: str = "") -> None:
        if self.session is None:
            return
        events = [str(ev) for ev in (self.session.last_info.get("auto_executed") or []) if str(ev).strip()]
        if not events:
            return
        for ev in events:
            low = ev.lower()
            if (
                "coin flip:" in low
                or "opening coin flip" in low
                or "will go first" in low
                or "pokemon checkup:" in low
                or "confusion:" in low
                or "is now confused" in low
                or "protected from" in low
                or "can't retreat" in low
                or "goes first" in low
            ):
                self.event_log.append({"actor": "SYS", "text": ev})

        turn_num = int(getattr(self.session.env.gamestate, "turn_number", 0))
        flip = _extract_coin_flips(
            events,
            turn_num=turn_num,
            actor_tag=actor_tag,
            context_label=context_label,
            seq=self._coin_flip_seq + 1,
        )
        if flip is not None:
            self._coin_flip_seq += 1
            self.last_coin_flip = flip

    def _auto_advance_ai(self, max_ai_steps: int = 250) -> None:
        if self.session is None or self.ai is None:
            return
        steps = 0
        while not self.session.done and self.session.acting_player != self.human_id and steps < max_ai_steps:
            actor = self.session.acting_player
            obs_ai = self.session.observe(actor)
            ai_idx = self.ai.select_action_index(obs_ai, self.session.last_info)
            action_obj = self.session.available_actions[ai_idx]
            label = self.session.describe_action(action_obj)
            self._record_trainer_play("AI", action_obj, label)
            self.session.step_index(ai_idx, elapsed_seconds=3)
            self.event_log.append({"actor": "AI", "text": label})
            self._consume_auto_events("AI", label)
            steps += 1
        self._record_outcome_if_done()

    def _build_legal_actions_view(self) -> list[dict[str, Any]]:
        if self.session is None or self.session.done or self.session.acting_player != self.human_id:
            return []
        avail = self.session.available_actions
        is_choosing = bool(self.session.last_info.get("is_choosing_card", False))
        prompt = self.session.last_info.get("prompt")
        is_hidden_pick = bool(
            is_choosing
            and (
                getattr(prompt, "hidden", False)
                or "prize" in str(getattr(prompt, "tips", "")).lower()
            )
        )

        if is_hidden_pick and avail:
            first_act = avail[0]
            count = len(getattr(first_act, "chosen", []) or [])
            noun = "Prize Card" if count == 1 else "Prize Cards"
            return [
                {
                    "index": 0,
                    "label": f"Take {count} {noun}" if count > 0 else "Continue",
                    "raw_label": self.session.describe_action(first_act),
                    "category": "choice",
                    "duplicate_count": 1,
                }
            ]

        state = self.session.env.gamestate
        human_player = state.player1 if self.human_id == PlayerId.PLAYER1 else state.player2
        opp_player = state.player2 if self.human_id == PlayerId.PLAYER1 else state.player1

        grouped: list[dict[str, Any]] = []
        seen_labels: dict[str, dict[str, Any]] = {}

        for idx, act in enumerate(avail):
            raw_label = self.session.describe_action(act)
            cls_name = type(act).__name__

            label = raw_label
            if cls_name in ("AttachEnergyAction", "UseToolAction", "EvolvePokemonAction"):
                tgt = getattr(act, "target", None)
                if tgt is not None:
                    label = f"{raw_label}{_format_target_tag(tgt, human_player.bench)}"
            elif cls_name == "UseAbilityAction":
                src = getattr(act, "source", None)
                if src is not None:
                    label = f"{raw_label}{_format_target_tag(src, human_player.bench)}"
            elif cls_name == "ChooseCardAction":
                chosen = list(getattr(act, "chosen", []) or [])
                if len(chosen) == 1:
                    c0 = chosen[0]
                    c_pos = getattr(c0, "position", None)
                    if c_pos in (PokemonPosition.ACTIVE, PokemonPosition.BENCH):
                        bench_ref = human_player.bench if c0 in human_player.bench else opp_player.bench
                        label = f"{raw_label}{_format_target_tag(c0, bench_ref)}"

            if label in seen_labels:
                seen_labels[label]["duplicate_count"] += 1
                continue

            entry = {
                "index": idx,
                "label": label,
                "raw_label": raw_label,
                "category": _action_category(act, is_choosing),
                "duplicate_count": 1,
            }
            seen_labels[label] = entry
            grouped.append(entry)

        return grouped

    @staticmethod
    def _sanitize_review_record(rec: dict[str, Any] | None, hide_odds: bool) -> dict[str, Any] | None:
        if rec is None:
            return None
        out = {
            "history_step_index": int(rec.get("history_step_index", 0)),
            "turn_number": int(rec.get("turn_number", 0)),
            "grade": str(rec.get("grade", "GOOD")),
            "chosen_label": str(rec.get("chosen_label", "")),
            "best_label": str(rec.get("best_label", "")),
            "why": str(rec.get("why", "")),
            "equity_delta_pct": None if hide_odds else rec.get("_raw_delta", rec.get("equity_delta_pct")),
            "best_wp_pct": None if hide_odds else rec.get("_raw_best_wp", rec.get("best_wp_pct")),
            "chosen_wp_pct": None if hide_odds else rec.get("_raw_chosen_wp", rec.get("chosen_wp_pct")),
        }
        if hide_odds:
            from src.coach.live_coach import _strip_pct_text
            out["why"] = _strip_pct_text(out["why"])
        return out

    def _estimate_chosen_wp_pct(
        self,
        obs_before: dict[str, Any],
        avail: list[Any],
        action_index: int,
        top_lines: list[dict[str, Any]],
        fallback_wp_pct: float,
        info_before: dict[str, Any] | None = None,
        grader_agent: MasterAgent | None = None,
    ) -> float:
        chosen_sig = action_signature(avail[action_index], self.session.env.gamestate if self.session else None)
        for ln in top_lines:
            ln_idx = int(ln.get("action_index", -1))
            if ln_idx == action_index or (
                0 <= ln_idx < len(avail)
                and action_signature(avail[ln_idx], self.session.env.gamestate if self.session else None) == chosen_sig
            ):
                if ln.get("win_equity_pct") is not None:
                    return float(ln["win_equity_pct"])
        eval_agent = grader_agent or self.coach_grader or self.coach_master
        if eval_agent is None or not self.player_lines or not self.opp_lines:
            return fallback_wp_pct
        info_arg = (
            info_before
            if info_before is not None
            else {"raw_available_actions": avail, "is_choosing_card": False}
        )
        try:
            val = eval_agent.searcher.evaluate_action(
                obs=obs_before,
                info=info_arg,
                action_idx=action_index,
                self_deck_lines=self.player_lines,
                opp_deck_lines=self.opp_lines,
                seed=int(getattr(eval_agent, "seed", 771)),
            )
            if val is not None:
                return round(100.0 * float(val), 1)
            return fallback_wp_pct
        except Exception:
            return fallback_wp_pct

    def step_human_action(self, action_index: int, elapsed_seconds: int = 2) -> dict[str, Any]:
        with self._lock:
            if self.session is None or self.coach_ai is None:
                raise RuntimeError("No active match. Start a match first.")
            if self.session.done:
                raise ValueError("Game is already finished.")
            if self.session.acting_player != self.human_id:
                self._auto_advance_ai()
                return self.build_state_payload()

            avail = self.session.available_actions
            if action_index < 0 or action_index >= len(avail):
                raise IndexError(f"Action index {action_index} out of range (0..{len(avail) - 1})")

            chosen_label = self.session.describe_action(avail[action_index])
            self.pre_move_advice = None
            self.last_coach_note = None

            if (
                self.mode == "coaching"
                and not self.session.last_info.get("is_choosing_card", False)
                and len(avail) > 1
            ):
                obs_before = self.session.observe(self.human_id)
                info_before = self.session.last_info
                turn_num = int(obs_before.get("turn_number", 0))
                hist_idx = len(self.session.history)
                cache_key = (turn_num, hist_idx, self.mode)
                eval_agent: MasterAgent | None = None
                if self._cached_coach_key == cache_key and self._cached_coach_search is not None:
                    coach_eval = self._cached_coach_search
                    eval_agent = self.coach_master or self.coach_grader
                else:
                    grader = self.coach_grader or self.coach_master
                    eval_agent = grader
                    if grader is not None and self.player_lines and self.opp_lines:
                        coach_eval = analyze_live_coach_with_search(
                            obs=obs_before,
                            info=info_before,
                            master_agent=grader,
                            your_deck_counts=self.player_counts,
                            opp_deck_counts=self.opp_counts,
                            your_archetype=self.your_archetype_label,
                            opp_archetype=self.opp_archetype_label
                            or PLAYABLE_DECKS.get(self.opp_deck_key, {}).get("archetype", self.match.deck2_name if self.match else ""),
                            hide_odds=False,
                            expert_kb=ExpertKnowledgeBase(active_format_id=self.active_format_id),
                            describe_fn=self.session.describe_action,
                        )
                    else:
                        coach_eval = None

                if coach_eval and coach_eval.get("top_lines"):
                    top_lines = coach_eval["top_lines"]
                    best_ln = top_lines[0]
                    best_label = str(best_ln.get("action_label", ""))
                    raw_best_wp = best_ln.get("win_equity_pct")
                    if raw_best_wp is None:
                        raw_best_wp = coach_eval.get("win_prob_pct")
                    best_wp_pct = float(raw_best_wp) if raw_best_wp is not None else 50.0
                    chosen_wp_pct = self._estimate_chosen_wp_pct(
                        obs_before,
                        avail,
                        action_index,
                        top_lines,
                        fallback_wp_pct=max(0.0, best_wp_pct - 2.5),
                        info_before=info_before,
                        grader_agent=eval_agent,
                    )
                    if action_index == int(best_ln.get("action_index", -1)) or chosen_label == best_label:
                        chosen_wp_pct = best_wp_pct
                    g_info = grade_move_equity(best_wp_pct, chosen_wp_pct, hide_odds=False)
                    raw_delta = float(chosen_wp_pct - best_wp_pct)
                    if chosen_label == best_label:
                        why_txt = f"Matched top search line '{best_label}'."
                    elif g_info["grade"] == "EXCELLENT":
                        why_txt = (
                            f"Chose strong alternative '{chosen_label}' "
                            f"(within {raw_delta:+.1f}% of top line '{best_label}')."
                        )
                    else:
                        why_txt = f"Coach preferred '{best_label}': {best_ln.get('why_plain_english', '')}"
                    review_rec = {
                        "history_step_index": hist_idx,
                        "turn_number": turn_num,
                        "grade": g_info["grade"],
                        "chosen_label": chosen_label,
                        "best_label": best_label,
                        "why": why_txt,
                        "_raw_delta": round(raw_delta, 2),
                        "_raw_best_wp": round(best_wp_pct, 2),
                        "_raw_chosen_wp": round(chosen_wp_pct, 2),
                    }
                    self.decision_reviews.append(review_rec)
                    self.last_move_review = self._sanitize_review_record(review_rec, self.hide_odds)
                    if chosen_label != best_label:
                        self.last_coach_note = (
                            f"You chose '{chosen_label}'; Coach preferred '{best_label}' ({g_info['grade']})."
                        )
                else:
                    rec_idx = self.coach_ai.select_action_index(obs_before, self.session.last_info)
                    rec_label = self.session.describe_action(avail[rec_idx])
                    if chosen_label != rec_label:
                        self.last_coach_note = (
                            f"You chose '{chosen_label}'; Coach preferred '{rec_label}'."
                        )

            self._cached_coach_key = None
            self._cached_coach_search = None
            self._record_trainer_play("YOU", avail[action_index], chosen_label)
            self.session.step_index(action_index, elapsed_seconds=max(1, min(int(elapsed_seconds), 600)))
            self.event_log.append({"actor": "YOU", "text": chosen_label})
            self._consume_auto_events("YOU", chosen_label)
            self._auto_advance_ai()
            self._record_outcome_if_done()
            return self.build_state_payload()

    def ask_coach(self) -> dict[str, Any]:
        with self._lock:
            if self.session is None or self.coach_ai is None:
                raise RuntimeError("No active match.")
            if self.mode != "coaching":
                raise PermissionError("Pre-move Coach advice is allowed in Coaching Mode only.")
            if self.session.done:
                raise ValueError("Game is already finished.")

            avail = self.session.available_actions
            obs = self.session.observe(self.human_id)
            turn_num = int(obs.get("turn_number", 0))
            hist_idx = len(self.session.history)
            cache_key = (turn_num, hist_idx, self.mode)

            if self.coach_master is not None and self.player_lines and self.opp_lines and not self.session.last_info.get("is_choosing_card", False):
                if self._cached_coach_key == cache_key and self._cached_coach_search is not None:
                    coach_eval = self._cached_coach_search
                else:
                    coach_eval = analyze_live_coach_with_search(
                        obs=obs,
                        info=self.session.last_info,
                        master_agent=self.coach_master,
                        your_deck_counts=self.player_counts,
                        opp_deck_counts=self.opp_counts,
                        your_archetype=self.your_archetype_label,
                        opp_archetype=self.opp_archetype_label
                        or PLAYABLE_DECKS.get(self.opp_deck_key, {}).get("archetype", self.match.deck2_name if self.match else ""),
                        hide_odds=False,
                        expert_kb=ExpertKnowledgeBase(active_format_id=self.active_format_id),
                        describe_fn=self.session.describe_action,
                    )
                    self._cached_coach_key = cache_key
                    self._cached_coach_search = coach_eval
                top_lines = coach_eval.get("top_lines") or []
                if top_lines:
                    rec_idx = int(top_lines[0]["action_index"])
                    rec_label = str(top_lines[0]["action_label"])
                else:
                    rec_idx = self.coach_ai.select_action_index(obs, self.session.last_info)
                    rec_label = self.session.describe_action(avail[rec_idx])
            else:
                rec_idx = self.coach_ai.select_action_index(obs, self.session.last_info)
                rec_label = self.session.describe_action(avail[rec_idx])

            self.pre_move_advice = {
                "action_index": rec_idx,
                "action_label": rec_label,
            }
            st_payload = self.build_state_payload()
            return {
                "advice": self.pre_move_advice,
                "coach": st_payload.get("coach"),
                "state": st_payload,
            }

    def undo(self) -> dict[str, Any]:
        with self._lock:
            if self.session is None:
                raise RuntimeError("No active match.")
            if self.mode != "coaching":
                raise PermissionError("Undo is allowed in Coaching Mode only.")
            self._revert_recorded_outcome_if_any()
            ok = self.session.undo_to_player_turn(self.human_id)
            if isinstance(self.ai, MasterAgent):
                self.ai.clear_plan_cache()
            # Strict < pruning: step indices >= len(self.session.history) were reverted!
            kept_len = len(self.session.history)
            self.decision_reviews = [
                r for r in self.decision_reviews if int(r.get("history_step_index", 0)) < kept_len
            ]
            self.last_move_review = (
                self._sanitize_review_record(self.decision_reviews[-1], self.hide_odds)
                if self.decision_reviews
                else None
            )
            self._clear_coach_caches()
            self.last_played_trainer = None
            self.last_coin_flip = None
            self.last_coach_note = "Reverted to your previous decision." if ok else "Nothing to undo yet."
            if ok:
                self.event_log.append({"actor": "SYS", "text": "Undo: reverted to your previous decision."})
            return self.build_state_payload()

    def get_postgame_review(self) -> dict[str, Any]:
        with self._lock:
            if self.session is None:
                raise RuntimeError("No active match.")
            if self.mode != "coaching":
                raise PermissionError("Post-game review is allowed in Coaching Mode only.")
            return build_postgame_review(self.decision_reviews, hide_odds=self.hide_odds)

    def toggle_odds(self, hide_odds: bool) -> dict[str, Any]:
        with self._lock:
            self.hide_odds = bool(hide_odds)
            self.last_move_review = (
                self._sanitize_review_record(self.decision_reviews[-1], self.hide_odds)
                if self.decision_reviews
                else None
            )
            return self.build_state_payload()

    def save_replay(self) -> dict[str, Any]:
        with self._lock:
            if self.session is None or self.match is None:
                raise RuntimeError("No active match to save.")
            path = save_game_replay(f"web_g{self.match.game_number}", self.session.export_replay())
            self.event_log.append({"actor": "SYS", "text": f"Saved replay: {path.name}"})
            return {"filename": path.name, "path": str(path)}

    def _build_card_picker_payload(self) -> dict[str, Any] | None:
        """Build a visual card-image picker payload for ChooseCardAction prompts (with Prize Check for deck searches)."""
        if self.session is None or self.session.done or self.session.acting_player != self.human_id:
            return None
        if not self.session.last_info.get("is_choosing_card", False):
            return None
        avail = self.session.available_actions
        if not avail:
            return None

        prompt = self.session.last_info.get("prompt")
        tips = str(getattr(prompt, "tips", "") or "")
        tips_low = tips.lower()
        if getattr(prompt, "hidden", False) or "prize" in tips_low:
            return None

        # Skip synthetic mode/attack/damage-counter choices (keep those as clean buttons)
        first_chosen = next((getattr(a, "chosen", []) for a in avail if getattr(a, "chosen", [])), [])
        if first_chosen and (
            hasattr(first_chosen[0], "damage_counters")
            or hasattr(first_chosen[0], "copied_attack")
            or hasattr(first_chosen[0], "mode_key")
        ):
            return None

        state = self.session.env.gamestate
        human_player = state.player1 if self.human_id == PlayerId.PLAYER1 else state.player2
        opp_player = state.player2 if self.human_id == PlayerId.PLAYER1 else state.player1

        # Map each unique selectable card instance -> stable picker uid
        card_uid_map: dict[int, str] = {}
        selectable_cards: list[dict[str, Any]] = []
        from_deck = False

        def _zone_label(c: Any) -> str:
            if c in human_player.left:
                return "Deck"
            if c in human_player.hand:
                return "Hand"
            if c in human_player.discard:
                return "Discard"
            if c in human_player.active:
                return "Your Active"
            if c in human_player.bench:
                return f"Your Bench #{human_player.bench.index(c) + 1}"
            if c in opp_player.active:
                return "Opp Active"
            if c in opp_player.bench:
                return f"Opp Bench #{opp_player.bench.index(c) + 1}"
            if c in opp_player.discard:
                return "Opp Discard"
            return ""

        for act in avail:
            for c in getattr(act, "chosen", []) or []:
                oid = id(c)
                if oid not in card_uid_map:
                    uid = f"c{len(card_uid_map)}"
                    card_uid_map[oid] = uid
                    if c in human_player.left:
                        from_deck = True
                    sc = str(getattr(c, "set_name", "") or "")
                    num = str(getattr(c, "number", "") or "")
                    nm = str(getattr(c, "name", "Card") or "Card")
                    selectable_cards.append(
                        {
                            "uid": uid,
                            "name": nm,
                            "set_name": sc,
                            "number": num,
                            "zone": _zone_label(c),
                            "hp": int(getattr(c, "hp", 0) or 0) if hasattr(c, "hp") else None,
                            "max_hp": int(getattr(c, "max_hp", getattr(c, "hp", 0)) or 0) if hasattr(c, "hp") else None,
                            "image_url": resolve_card_image_url(nm, sc, num),
                            "selectable": True,
                        }
                    )

        if not selectable_cards:
            return None

        min_sel = min(len(getattr(a, "chosen", []) or []) for a in avail)
        max_sel = max(len(getattr(a, "chosen", []) or []) for a in avail)

        combo_to_action: dict[str, int] = {}
        for idx, act in enumerate(avail):
            uids = sorted(card_uid_map[id(c)] for c in (getattr(act, "chosen", []) or []) if id(c) in card_uid_map)
            key = ",".join(uids)
            if key not in combo_to_action:
                combo_to_action[key] = idx

        # If searching your own deck, include full deck list (sorted nicely) for Prize Checking!
        full_deck: list[dict[str, Any]] = []
        if from_deck:
            def _deck_sort_key(c: Any) -> tuple[int, str]:
                st = getattr(getattr(c, "superType", None), "name", "Z")
                order = {"POKEMON": 0, "TRAINER": 1, "ENERGY": 2}.get(st, 3)
                return (order, str(getattr(c, "name", "")))

            for c in sorted(list(human_player.left), key=_deck_sort_key):
                oid = id(c)
                sc = str(getattr(c, "set_name", "") or "")
                num = str(getattr(c, "number", "") or "")
                nm = str(getattr(c, "name", "Card") or "Card")
                full_deck.append(
                    {
                        "uid": card_uid_map.get(oid),
                        "name": nm,
                        "set_name": sc,
                        "number": num,
                        "zone": "Deck",
                        "image_url": resolve_card_image_url(nm, sc, num),
                        "selectable": oid in card_uid_map,
                    }
                )

        return {
            "tips": tips,
            "min_select": min_sel,
            "max_select": max_sel,
            "from_deck": from_deck,
            "cards": selectable_cards,
            "full_deck": full_deck,
            "combo_to_action": combo_to_action,
            "zero_action_index": combo_to_action.get(""),
        }

    def _build_interactive_payload(self) -> dict[str, Any]:
        """Map hand cards (for drag-and-drop) and board Pokemon (for click menus) to exact action indices."""
        empty = {
            "hand": {},
            "active": {"attacks": [], "abilities": [], "retreat": None},
            "bench": {},
            "pass_turn": None,
        }
        if (
            self.session is None
            or self.session.done
            or self.session.acting_player != self.human_id
            or self.session.last_info.get("is_choosing_card", False)
        ):
            return empty

        state = self.session.env.gamestate
        human_player = state.player1 if self.human_id == PlayerId.PLAYER1 else state.player2
        hand_id_to_idx = {id(c): i for i, c in enumerate(human_player.hand)}
        active_id = id(human_player.active[0]) if human_player.active else None
        bench_id_to_idx = {id(m): i for i, m in enumerate(human_player.bench)}

        hand_map: dict[str, dict[str, Any]] = {}
        active_info: dict[str, Any] = {"attacks": [], "abilities": [], "retreat": None}
        bench_map: dict[str, dict[str, Any]] = {}
        pass_idx: int | None = None

        def _ensure_hand(h_idx: int) -> dict[str, Any]:
            k = str(h_idx)
            if k not in hand_map:
                hand_map[k] = {
                    "play_bench": None,
                    "play_trainer": None,
                    "play_stadium": None,
                    "hand_abilities": [],
                    "targets": [],
                }
            return hand_map[k]

        def _ensure_bench(b_idx: int) -> dict[str, Any]:
            k = str(b_idx)
            if k not in bench_map:
                bench_map[k] = {"abilities": []}
            return bench_map[k]

        for idx, act in enumerate(self.session.available_actions):
            cls = type(act).__name__
            src = getattr(act, "source", None)
            tgt = getattr(act, "target", None)
            label = self.session.describe_action(act)

            if cls == "PassTurn":
                pass_idx = idx
            elif cls == "PlayPokemonAction" and id(src) in hand_id_to_idx:
                _ensure_hand(hand_id_to_idx[id(src)])["play_bench"] = idx
            elif cls in ("UseItemAction", "UseSupporterAction") and id(src) in hand_id_to_idx:
                _ensure_hand(hand_id_to_idx[id(src)])["play_trainer"] = idx
            elif cls == "PutStadiumAction" and id(src) in hand_id_to_idx:
                _ensure_hand(hand_id_to_idx[id(src)])["play_stadium"] = idx
            elif cls in ("EvolvePokemonAction", "AttachEnergyAction", "UseToolAction") and id(src) in hand_id_to_idx:
                entry = _ensure_hand(hand_id_to_idx[id(src)])
                kind = "evolve" if cls == "EvolvePokemonAction" else ("energy" if cls == "AttachEnergyAction" else "tool")
                if id(tgt) == active_id:
                    entry["targets"].append({"zone": "active", "slot": 0, "index": idx, "kind": kind, "label": label})
                elif id(tgt) in bench_id_to_idx:
                    entry["targets"].append({"zone": "bench", "slot": bench_id_to_idx[id(tgt)], "index": idx, "kind": kind, "label": label})
            elif cls == "AttackAction" and id(src) == active_id:
                atk = getattr(act, "attack", None)
                active_info["attacks"].append(
                    {
                        "index": idx,
                        "name": str(getattr(atk, "name", "Attack")),
                        "damage": int(getattr(atk, "damage", 0) or 0),
                        "label": label,
                    }
                )
            elif cls == "RetreatAction":
                active_info["retreat"] = idx
            elif cls == "UseAbilityAction":
                ab_name = str(getattr(getattr(act, "ability", None), "name", "Ability"))
                if id(src) == active_id:
                    active_info["abilities"].append({"index": idx, "name": ab_name, "label": label})
                elif id(src) in bench_id_to_idx:
                    _ensure_bench(bench_id_to_idx[id(src)])["abilities"].append({"index": idx, "name": ab_name, "label": label})
                elif id(src) in hand_id_to_idx:
                    _ensure_hand(hand_id_to_idx[id(src)])["hand_abilities"].append({"index": idx, "name": ab_name, "label": label})

        return {
            "hand": hand_map,
            "active": active_info,
            "bench": bench_map,
            "pass_turn": pass_idx,
        }

    def build_state_payload(self) -> dict[str, Any]:
        with self._lock:
            if self.session is None or self.match is None:
                return {"active": False, "meta": self.get_meta()}

            obs = self.session.observe(self.human_id)
            me = obs["self"]
            opp = obs["opponent"]
            assert opp["hand"] is None

            coach_payload: dict[str, Any] | None = None
            if self.mode == "coaching":
                turn_num = int(obs.get("turn_number", 0))
                hist_idx = len(self.session.history)
                cache_key = (turn_num, hist_idx, self.mode)
                cached_search = (
                    self._cached_coach_search
                    if self._cached_coach_key == cache_key and self._cached_coach_search is not None
                    else None
                )
                if cached_search is not None:
                    snap = dict(cached_search)
                else:
                    snap = analyze_live_position(
                        obs,
                        your_deck_counts=self.player_counts,
                        opp_deck_counts=self.opp_counts,
                        opp_archetype=self.opp_archetype_label
                        or PLAYABLE_DECKS.get(self.opp_deck_key, {}).get("archetype", self.match.deck2_name),
                        hide_odds=self.hide_odds,
                    )

                mistake_review = (
                    build_postgame_review(self.decision_reviews, hide_odds=self.hide_odds)
                    if self.session.done
                    else None
                )

                coach_payload = {
                    "your_easiest_map": snap["your_easiest_map"],
                    "opponent_easiest_map": snap["opponent_easiest_map"],
                    "denial_warnings": snap["denial_warnings"],
                    "threat_reliability": snap["threat_reliability"],
                    "threats": [
                        {
                            "name": t["name"] if isinstance(t, dict) else t.name,
                            "category": t["category"] if isinstance(t, dict) else t.category,
                            "estimated_likelihood": t.get("estimated_likelihood") if isinstance(t, dict) else t.estimated_likelihood,
                            "in_hand_prob": t.get("in_hand_prob") if isinstance(t, dict) else t.in_hand_prob,
                            "next_turn_prob": t.get("next_turn_prob") if isinstance(t, dict) else t.next_turn_prob,
                            "remaining_copies": t.get("remaining_copies") if isinstance(t, dict) else t.remaining_copies,
                            "mitigation": t["mitigation"] if isinstance(t, dict) else t.mitigation,
                            "play_around_cost": t["play_around_cost"] if isinstance(t, dict) else t.play_around_cost,
                        }
                        for t in (snap.get("threats") or [])
                    ],
                    "odds_hidden": bool(self.hide_odds),
                    "win_prob_pct": None if self.hide_odds else snap.get("win_prob_pct"),
                    "win_prob_reliability": snap.get("win_prob_reliability"),
                    "draw_and_prize_odds": {} if self.hide_odds else snap.get("draw_and_prize_odds", {}),
                    "last_coach_note": self.last_coach_note,
                    "pre_move_advice": self.pre_move_advice,
                    "top_lines": list(snap.get("top_lines") or []),
                    "opponent_counterplay": list(snap.get("opponent_counterplay") or []),
                    "last_move_review": self._sanitize_review_record(
                        self.decision_reviews[-1], self.hide_odds
                    )
                    if self.decision_reviews
                    else None,
                    "mistake_review": mistake_review,
                }
                if self.hide_odds:
                    coach_payload = strip_odds_from_coach_payload(coach_payload)

            prompt = self.session.last_info.get("prompt")
            prompt_tips = str(getattr(prompt, "tips", "") or "") if prompt else ""

            winner_label = None
            if self.session.done:
                if self.session.winner == PlayerId.PLAYER1:
                    winner_label = f"You ({self.match.deck1_name})"
                elif self.session.winner == PlayerId.PLAYER2:
                    winner_label = f"AI ({self.match.deck2_name})"
                else:
                    winner_label = "Draw (Time)"

            is_turn_order = bool(getattr(self.session.env.gamestate, "_turn_order_choosing", False))
            chosen_first_id = getattr(self.session.env.gamestate, "_chosen_first_player_id", None)
            going_first: str | None = None
            if chosen_first_id == self.human_id:
                going_first = "you"
            elif chosen_first_id is not None:
                going_first = "opponent"

            return {
                "active": True,
                "mode": self.mode,
                "ai_level": self.ai_level,
                "bo3": self.bo3,
                "hide_odds": self.hide_odds,
                "seed": self.session.seed,
                "turn_number": obs.get("turn_number", 0),
                "going_first": going_first,
                "turn_order_choosing": is_turn_order,
                "done": self.session.done,
                "winner": winner_label,
                "can_next_bo3_game": bool(self.bo3 and self.session.done and not self.match.is_match_over),
                "match_score": {
                    "game_number": self.match.game_number,
                    "p1_wins": self.match.p1_wins,
                    "p2_wins": self.match.p2_wins,
                    "ties": self.match.ties,
                    "match_winner": self.match.match_winner,
                    "is_match_over": self.match.is_match_over,
                    "deck1_name": self.match.deck1_name,
                    "deck2_name": self.match.deck2_name,
                },
                "clock": {
                    "formatted": self.session.clock.format_remaining(),
                    "remaining_seconds": self.session.clock.remaining_seconds,
                    "overtime_remaining_seconds": self.session.clock.overtime_remaining_seconds,
                    "time_called": self.session.clock.time_called,
                    "extra_turns_remaining": self.session.clock.extra_turns_remaining,
                },
                "stadium": [_enrich_card(s) for s in obs.get("stadium", [])],
                "last_played_trainer": self.last_played_trainer,
                "last_coin_flip": self.last_coin_flip,
                "self": {
                    "active": [_enrich_pokemon(m) for m in me.get("active", [])],
                    "bench": [_enrich_pokemon(m) for m in me.get("bench", [])],
                    "bench_size": int(getattr(self.session.env.gamestate.player1 if self.human_id == PlayerId.PLAYER1 else self.session.env.gamestate.player2, "benchSize", 5)),
                    "hand": [] if is_turn_order else [_enrich_card(c) for c in (me.get("hand") or [])],
                    "hand_count": 0 if is_turn_order else me.get("hand_count", 0),
                    "deck_count": me.get("deck_count", 0),
                    "prize_count": me.get("prize_count", 0),
                    "discard": [_enrich_card(c) for c in me.get("discard", [])],
                    "fighting_damage_bonus": int(me.get("fighting_damage_bonus", 0)),
                },
                "opponent": {
                    "active": [_enrich_pokemon(m) for m in opp.get("active", [])],
                    "bench": [_enrich_pokemon(m) for m in opp.get("bench", [])],
                    "bench_size": int(getattr(self.session.env.gamestate.player2 if self.human_id == PlayerId.PLAYER1 else self.session.env.gamestate.player1, "benchSize", 5)),
                    "hand": None,
                    "hand_count": opp.get("hand_count", 0),
                    "deck_count": opp.get("deck_count", 0),
                    "prize_count": opp.get("prize_count", 0),
                    "discard": [_enrich_card(c) for c in opp.get("discard", [])],
                    "fighting_damage_bonus": int(opp.get("fighting_damage_bonus", 0)),
                },
                "is_choosing_card": bool(self.session.last_info.get("is_choosing_card", False)),
                "prompt_tips": prompt_tips,
                "legal_actions": self._build_legal_actions_view(),
                "card_picker": self._build_card_picker_payload(),
                "interactive": self._build_interactive_payload(),
                "coach": coach_payload,
                "event_log": list(self.event_log),
                "meta": self.get_meta(),
            }

    def analyze_position(self, spec: dict[str, Any], hide_odds: bool = False) -> dict[str, Any]:
        """Validate a custom position against ptcg-engine StateChecker and run Stage 5B Live Coach on it."""
        import copy

        with self._lock:
            player_deck = str(spec.get("player_deck", "mega_lucario_hariyama_las_vegas"))
            opp_deck = str(spec.get("opp_deck", "dragapult_ex_las_vegas"))
            if player_deck not in PLAYABLE_DECKS:
                raise ValueError(f"Unknown player_deck: {player_deck}")
            if opp_deck not in PLAYABLE_DECKS:
                raise ValueError(f"Unknown opp_deck: {opp_deck}")

            d1_lines, d1_counts = load_config_deck_lines(player_deck)
            d2_lines, d2_counts = load_config_deck_lines(opp_deck)
            temp_session = EngineSession(
                deck1_lines=d1_lines,
                deck2_lines=d2_lines,
                seed=int(spec.get("seed", 2027) or 2027),
                mode="coaching",
                deck1_name=PLAYABLE_DECKS[player_deck]["label"],
                deck2_name=PLAYABLE_DECKS[opp_deck]["label"],
                initial_position_spec=copy.deepcopy(spec),
            )
            try:
                obs = temp_session.observe(PlayerId.PLAYER1)
                avail = temp_session.available_actions
                legal_labels = [temp_session.describe_action(a) for a in avail] if temp_session.acting_player == PlayerId.PLAYER1 else []

                if temp_session.acting_player == PlayerId.PLAYER1 and avail and not temp_session.last_info.get("is_choosing_card", False):
                    ed_master = MasterAgent(
                        self_deck_lines=d1_lines,
                        opp_deck_lines=d2_lines,
                        seed=99,
                        time_budget_seconds=1.2,
                        max_determinizations=3,
                    )
                    snap = analyze_live_coach_with_search(
                        obs=obs,
                        info=temp_session.last_info,
                        master_agent=ed_master,
                        your_deck_counts=d1_counts,
                        opp_deck_counts=d2_counts,
                        your_archetype=PLAYABLE_DECKS[player_deck]["archetype"],
                        opp_archetype=PLAYABLE_DECKS[opp_deck]["archetype"],
                        hide_odds=bool(hide_odds),
                        expert_kb=ExpertKnowledgeBase(active_format_id=self.active_format_id),
                        describe_fn=temp_session.describe_action,
                    )
                    rec_label = snap["top_lines"][0]["action_label"] if snap.get("top_lines") else None
                else:
                    snap = analyze_live_position(
                        obs,
                        your_deck_counts=d1_counts,
                        opp_deck_counts=d2_counts,
                        opp_archetype=PLAYABLE_DECKS[opp_deck]["archetype"],
                        hide_odds=bool(hide_odds),
                    )
                    rec_label = None
                    if temp_session.acting_player == PlayerId.PLAYER1 and avail:
                        coach_bot = BaselineAgent(level="strong", seed=99)
                        rec_idx = coach_bot.select_action_index(obs, temp_session.last_info)
                        rec_label = temp_session.describe_action(avail[rec_idx])

                me = obs["self"]
                opp = obs["opponent"]
                coach_out = {
                    "your_easiest_map": snap["your_easiest_map"],
                    "opponent_easiest_map": snap["opponent_easiest_map"],
                    "denial_warnings": snap["denial_warnings"],
                    "threat_reliability": snap["threat_reliability"],
                    "threats": [
                        {
                            "name": t["name"] if isinstance(t, dict) else t.name,
                            "estimated_likelihood": t.get("estimated_likelihood") if isinstance(t, dict) else t.estimated_likelihood,
                            "in_hand_prob": t.get("in_hand_prob") if isinstance(t, dict) else t.in_hand_prob,
                            "mitigation": t["mitigation"] if isinstance(t, dict) else t.mitigation,
                            "play_around_cost": t["play_around_cost"] if isinstance(t, dict) else t.play_around_cost,
                        }
                        for t in (snap.get("threats") or [])
                    ],
                    "odds_hidden": bool(hide_odds),
                    "win_prob_pct": None if hide_odds else snap.get("win_prob_pct"),
                    "win_prob_reliability": snap.get("win_prob_reliability"),
                    "draw_and_prize_odds": {} if hide_odds else snap.get("draw_and_prize_odds", {}),
                    "top_lines": list(snap.get("top_lines") or []),
                    "opponent_counterplay": list(snap.get("opponent_counterplay") or []),
                }
                if hide_odds:
                    coach_out = strip_odds_from_coach_payload(coach_out) or coach_out
                return {
                    "valid": True,
                    "state_checker": "PASSED",
                    "turn_number": obs.get("turn_number", 4),
                    "active_turn": "you" if temp_session.acting_player == PlayerId.PLAYER1 else "opponent",
                    "recommended_action": rec_label,
                    "legal_action_count": len(legal_labels),
                    "sample_legal_actions": legal_labels[:12],
                    "board_preview": {
                        "stadium": [_enrich_card(s) for s in obs.get("stadium", [])],
                        "your_active": [_enrich_pokemon(m) for m in me.get("active", [])],
                        "your_bench": [_enrich_pokemon(m) for m in me.get("bench", [])],
                        "opp_active": [_enrich_pokemon(m) for m in opp.get("active", [])],
                        "opp_bench": [_enrich_pokemon(m) for m in opp.get("bench", [])],
                        "your_deck_count": me.get("deck_count", 0),
                        "opp_deck_count": opp.get("deck_count", 0),
                        "your_prizes": me.get("prize_count", 0),
                        "opp_prizes": opp.get("prize_count", 0),
                    },
                    "coach": coach_out,
                }
            finally:
                temp_session.close()

    def start_from_position(
        self,
        spec: dict[str, Any],
        mode: str = "coaching",
        ai_level: str = "strong",
        hide_odds: bool = False,
        seed: int | None = None,
    ) -> dict[str, Any]:
        """Launch a live playable match starting directly from a validated custom board position."""
        import copy

        with self._lock:
            player_deck = str(spec.get("player_deck", "mega_lucario_hariyama_las_vegas"))
            opp_deck = str(spec.get("opp_deck", "dragapult_ex_las_vegas"))
            if player_deck not in PLAYABLE_DECKS:
                raise ValueError(f"Unknown player_deck: {player_deck}")
            if opp_deck not in PLAYABLE_DECKS:
                raise ValueError(f"Unknown opp_deck: {opp_deck}")
            if mode not in ("coaching", "regular"):
                raise ValueError(f"Unknown mode: {mode}")
            if ai_level not in ("random", "basic", "strong", "master"):
                raise ValueError(f"Unknown ai_level: {ai_level}")

            actual_seed = int(seed) if seed is not None else random.randint(1000, 999999)
            d1_lines, d1_counts = load_config_deck_lines(player_deck)
            d2_lines, d2_counts = load_config_deck_lines(opp_deck)

            self.player_deck_key = player_deck
            self.opp_deck_key = opp_deck
            self.player_counts = d1_counts
            self.opp_counts = d2_counts
            self.your_archetype_label = PLAYABLE_DECKS[player_deck]["archetype"]
            self.opp_archetype_label = PLAYABLE_DECKS[opp_deck]["archetype"]
            self.mode = mode
            self.ai_level = ai_level
            self.bo3 = False
            self.hide_odds = bool(hide_odds)
            self.hide_odds = bool(hide_odds)

            d1_name = PLAYABLE_DECKS[player_deck]["label"]
            d2_name = PLAYABLE_DECKS[opp_deck]["label"]

            if self.session is not None:
                self.session.close()

            self.match = BestOfThreeMatch(
                deck1_lines=d1_lines,
                deck2_lines=d2_lines,
                base_seed=actual_seed,
                mode=mode,
                deck1_name=d1_name,
                deck2_name=d2_name,
            )
            self.match.game_number = 1
            self._build_agents(actual_seed, d1_lines, d2_lines, ai_level)

            self.session = EngineSession(
                deck1_lines=d1_lines,
                deck2_lines=d2_lines,
                seed=actual_seed,
                mode=mode,
                clock=self.match.clock,
                deck1_name=d1_name,
                deck2_name=d2_name,
                initial_position_spec=copy.deepcopy(spec),
            )
            self.recorded_outcome = None
            self._clear_coach_caches()
            self.decision_reviews = []
            self.last_move_review = None
            self.last_played_trainer = None
            self.last_coin_flip = None
            pos_title = str(spec.get("name") or "Custom Board Position")
            self.event_log = [
                {
                    "actor": "SYS",
                    "text": f"Loaded custom position '{pos_title}' (Turn {self.session.env.gamestate.turn_number}, AI:{ai_level}).",
                }
            ]
            self._auto_advance_ai()
            return self.build_state_payload()

    def set_active_format(self, format_id: str) -> dict[str, Any]:
        with self._lock:
            from src.deck_io.formats import load_format_meta

            meta = load_format_meta(format_id)
            self.active_format_id = meta["format_id"]
            return meta

    def inspect_replay_step(self, filename: str, step_index: int = 0) -> dict[str, Any]:
        """Deterministically replay a saved JSON match up to step_index and return board snapshot."""
        with self._lock:
            from src.deck_io.storage import load_game_replay

            payload = load_game_replay(filename)
            all_steps = list(payload.get("steps", []))
            total_steps = len(all_steps)
            clamped = max(0, min(int(step_index), total_steps))

            sliced = dict(payload)
            sliced["steps"] = all_steps[:clamped]
            session = EngineSession.load_replay(sliced)
            try:
                obs = session.observe(PlayerId.PLAYER1)
                me = obs["self"]
                opp = obs["opponent"]
                last_step = all_steps[clamped - 1] if clamped > 0 else None

                return {
                    "filename": Path(filename).name,
                    "step_index": clamped,
                    "total_steps": total_steps,
                    "turn_number": obs.get("turn_number", 0),
                    "done": session.done,
                    "winner": payload.get("winner"),
                    "deck1_name": payload.get("deck1_name", "Player 1"),
                    "deck2_name": payload.get("deck2_name", "Player 2"),
                    "mode": payload.get("mode", "coaching"),
                    "seed": payload.get("seed"),
                    "last_action": last_step,
                    "recent_steps": all_steps[max(0, clamped - 8) : clamped],
                    "stadium": [_enrich_card(s) for s in obs.get("stadium", [])],
                    "self": {
                        "active": [_enrich_pokemon(m) for m in me.get("active", [])],
                        "bench": [_enrich_pokemon(m) for m in me.get("bench", [])],
                        "hand": [_enrich_card(c) for c in (me.get("hand") or [])],
                        "hand_count": me.get("hand_count", 0),
                        "deck_count": me.get("deck_count", 0),
                        "prize_count": me.get("prize_count", 0),
                        "discard_count": len(me.get("discard", [])),
                    },
                    "opponent": {
                        "active": [_enrich_pokemon(m) for m in opp.get("active", [])],
                        "bench": [_enrich_pokemon(m) for m in opp.get("bench", [])],
                        "hand_count": opp.get("hand_count", 0),
                        "deck_count": opp.get("deck_count", 0),
                        "prize_count": opp.get("prize_count", 0),
                        "discard_count": len(opp.get("discard", [])),
                    },
                }
            finally:
                session.close()

    def resume_from_replay(
        self,
        filename: str,
        step_index: int | None = None,
        mode: str = "coaching",
        ai_level: str = "strong",
        hide_odds: bool = False,
    ) -> dict[str, Any]:
        """Load a saved replay up to step_index into the live match controller to continue playing."""
        with self._lock:
            from src.deck_io.storage import load_game_replay

            if mode not in ("coaching", "regular"):
                raise ValueError(f"Unknown mode: {mode}")
            if ai_level not in ("random", "basic", "strong", "master"):
                raise ValueError(f"Unknown ai_level: {ai_level}")

            payload = load_game_replay(filename)
            all_steps = list(payload.get("steps", []))
            clamped = len(all_steps) if step_index is None else max(0, min(int(step_index), len(all_steps)))

            sliced = dict(payload)
            sliced["steps"] = all_steps[:clamped]
            sliced["mode"] = mode
            session = EngineSession.load_replay(sliced)

            d1_name = str(payload.get("deck1_name", "Player 1"))
            d2_name = str(payload.get("deck2_name", "Player 2"))
            p_key = resolve_deck_key_from_name(d1_name)
            o_key = resolve_deck_key_from_name(d2_name, fallback="dragapult_ex_las_vegas")
            d1_counts = _counts_from_deck_lines(session.deck1_lines)
            d2_counts = _counts_from_deck_lines(session.deck2_lines)
            if not d1_counts:
                _, d1_counts = load_config_deck_lines(p_key)
            if not d2_counts:
                _, d2_counts = load_config_deck_lines(o_key)

            self.player_deck_key = p_key
            self.opp_deck_key = o_key
            self.player_counts = d1_counts
            self.opp_counts = d2_counts
            self.your_archetype_label = PLAYABLE_DECKS.get(p_key, {}).get("archetype", d1_name)
            self.opp_archetype_label = PLAYABLE_DECKS.get(o_key, {}).get("archetype", d2_name)
            self.mode = mode
            self.ai_level = ai_level
            self.bo3 = False
            self.hide_odds = bool(hide_odds)

            if self.session is not None:
                self.session.close()

            self.match = BestOfThreeMatch(
                deck1_lines=session.deck1_lines,
                deck2_lines=session.deck2_lines,
                base_seed=session.seed,
                mode=mode,
                deck1_name=d1_name,
                deck2_name=d2_name,
                clock=session.clock,
            )
            self.match.game_number = 1
            self.session = session
            self._build_agents(session.seed, session.deck1_lines, session.deck2_lines, ai_level)
            self.recorded_outcome = None
            self._clear_coach_caches()
            self.decision_reviews = []
            self.last_move_review = None
            self.last_played_trainer = None
            self.last_coin_flip = None
            self.event_log = [
                {
                    "actor": "SYS",
                    "text": f"Resumed replay '{Path(filename).name}' at step {clamped}/{len(all_steps)}.",
                }
            ]
            for s in all_steps[:clamped]:
                actor = "YOU" if int(s.get("acting_player", 1)) == 1 else "AI"
                self.event_log.append({"actor": actor, "text": str(s.get("action_label", ""))})

            self._auto_advance_ai()
            return self.build_state_payload()


def get_card_details(name: str = "", set_code: str = "", number: str = "") -> dict[str, Any]:
    """Lookup printed card text, attacks, abilities, and art URL from the engine registry."""
    from ptcg.core.card import PokemonCard
    from ptcg.core.card_registry import registry
    from src.cards.plugin_loader import register_trainer_cards
    from src.cards.registry_bridge import normalize_engine_id

    register_trainer_cards()
    sc = (set_code or "").strip().upper()
    num = (number or "").strip()
    low_name = (name or "").strip().lower()

    cls = None
    if sc and num:
        norm_id = normalize_engine_id(sc, num)
        cls = registry._cards.get(norm_id)
    if cls is None and low_name:
        # Fallback: match by card name in registry metadata
        for cid, meta in registry._meta.items():
            mname = str(getattr(meta, "name", "")).strip().lower()
            if mname == low_name or (
                low_name.startswith("basic ") and mname == low_name.removeprefix("basic ").strip()
            ):
                cls = registry._cards.get(cid)
                if cls is not None:
                    break

    image_url = resolve_card_image_url(name, sc, num)
    if cls is None:
        return {
            "found": False,
            "name": name or "Card",
            "set_name": sc,
            "number": num,
            "supertype": "CARD",
            "text": "Card details unavailable in local registry.",
            "abilities": [],
            "attacks": [],
            "image_url": image_url,
        }

    inst = cls()
    inst_sc = str(getattr(inst, "set_name", sc) or sc)
    inst_num = str(getattr(inst, "number", num) or num)
    if image_url is None:
        image_url = resolve_card_image_url(inst.name, inst_sc, inst_num)

    def _enum_name(v: Any) -> str:
        return getattr(v, "name", str(v))

    abilities = []
    for ab in getattr(inst, "ability", []) or []:
        ab_name = str(getattr(ab, "name", "") or "").strip()
        ab_text = str(getattr(ab, "text", "") or "").strip()
        if ab_name or ab_text:
            abilities.append(
                {
                    "name": ab_name or "Ability",
                    "type": _enum_name(getattr(ab, "abilityType", "Ability")),
                    "text": ab_text,
                }
            )

    attacks = []
    for atk in getattr(inst, "attacks", []) or []:
        attacks.append(
            {
                "name": str(getattr(atk, "name", "Attack")),
                "damage": int(getattr(atk, "damage", 0) or 0),
                "cost": [_enum_name(c) for c in (getattr(atk, "cost", []) or [])],
                "text": str(getattr(atk, "text", "") or ""),
            }
        )

    out: dict[str, Any] = {
        "found": True,
        "id": str(getattr(inst, "id", f"{inst_sc}-{inst_num}")),
        "name": str(getattr(inst, "name", name)),
        "set_name": sc or inst_sc,
        "number": num or inst_num,
        "supertype": _enum_name(getattr(inst, "superType", "CARD")),
        "card_type": _enum_name(getattr(inst, "cardType", "NONE")),
        "trainer_type": _enum_name(getattr(inst, "trainerType", "")) if getattr(inst, "trainerType", None) else None,
        "energy_type": _enum_name(getattr(inst, "energyType", "")) if getattr(inst, "energyType", None) else None,
        "text": str(getattr(inst, "text", "") or ""),
        "abilities": abilities,
        "attacks": attacks,
        "image_url": image_url,
    }
    if isinstance(inst, PokemonCard):
        out.update(
            {
                "hp": int(getattr(inst, "hp", 0) or 0),
                "stage": _enum_name(getattr(inst, "stage", "BASIC")),
                "prizes": int(getattr(inst, "prize", 1) or 1),
                "weakness": [_enum_name(w) for w in (getattr(inst, "weakness", []) or [])],
                "resistance": [_enum_name(r) for r in (getattr(inst, "resistance", []) or [])],
                "retreat_cost": len(getattr(inst, "retreat", []) or []),
                "evolve_from": list(getattr(inst, "evolveFrom", []) or []),
            }
        )
    return out
