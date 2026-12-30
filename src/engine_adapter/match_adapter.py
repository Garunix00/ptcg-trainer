from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "external" / "ptcg-engine" / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "external" / "ptcg-engine" / "src"))

from src.cards.plugin_loader import register_trainer_cards
from ptcg.core.card import EnergyCard, ToolCard
from ptcg.core.enums import CardType, PlayerId, PokemonPosition, SpecialCondition
from ptcg.core.envs import PokemonTCG


@dataclass
class MatchClock:
    total_seconds: int = 50 * 60            # Official Bo3 round: 50 minutes
    overtime_limit_seconds: int = 15 * 60   # 2026 TPCi overtime cap: 15 minutes
    extra_turns_on_time: int = 3            # 2026 TPCi end-of-round: +3 turns
    p1_spent_seconds: int = 0
    p2_spent_seconds: int = 0
    overtime_spent_seconds: int = 0
    time_called: bool = False
    extra_turns_remaining: int = 0

    @property
    def remaining_seconds(self) -> int:
        return max(0, self.total_seconds - (self.p1_spent_seconds + self.p2_spent_seconds))

    @property
    def overtime_remaining_seconds(self) -> int:
        if not self.time_called:
            return self.overtime_limit_seconds
        return max(0, self.overtime_limit_seconds - self.overtime_spent_seconds)

    @property
    def is_draw_by_time(self) -> bool:
        return self.time_called and (
            self.overtime_remaining_seconds == 0 or self.extra_turns_remaining == 0
        )

    def format_remaining(self) -> str:
        secs = self.overtime_remaining_seconds if self.time_called else self.remaining_seconds
        mins, rem = divmod(secs, 60)
        tag = f"OT (+{self.extra_turns_remaining} turns)" if self.time_called else "REG"
        return f"{mins:02d}:{rem:02d} [{tag}]"

    def tick(self, player: int, seconds: int) -> None:
        elapsed = max(0, int(seconds))
        prev_remaining = self.remaining_seconds
        if player == 1:
            self.p1_spent_seconds += elapsed
        else:
            self.p2_spent_seconds += elapsed

        if self.time_called:
            self.overtime_spent_seconds += elapsed
        elif self.remaining_seconds == 0:
            self.time_called = True
            self.extra_turns_remaining = self.extra_turns_on_time
            overflow = max(0, elapsed - prev_remaining)
            self.overtime_spent_seconds += overflow

    def end_overtime_turn(self) -> None:
        if self.time_called and self.extra_turns_remaining > 0:
            self.extra_turns_remaining -= 1


@dataclass
class ReplaySession:
    """Lightweight action-log session kept for backwards compatibility."""
    seed: int
    deck1_id: str
    deck2_id: str
    mode: str = "coaching"  # "regular" | "coaching"
    actions: list[str] = field(default_factory=list)
    clock: MatchClock = field(default_factory=MatchClock)

    def apply_action(self, action_repr: str, elapsed_seconds: int = 0, active_player: int = 1) -> None:
        self.actions.append(action_repr)
        self.clock.tick(active_player, elapsed_seconds)

    def undo_last(self) -> str | None:
        if self.mode != "coaching":
            raise PermissionError("Undo is allowed in Coaching Mode only.")
        if not self.actions:
            return None
        return self.actions.pop()


def prize_value_for_card(is_mega_ex: bool = False, is_ex: bool = False) -> int:
    if is_mega_ex:
        return 3
    if is_ex:
        return 2
    return 1


PLAYABLE_DECKS: dict[str, dict[str, str]] = {
    "mega_lucario_hariyama_las_vegas": {
        "key": "mega_lucario_hariyama_las_vegas",
        "label": "Mega Lucario ex / Hariyama",
        "short": "Mega Lucario ex",
        "archetype": "Mega Lucario ex / Hariyama",
    },
    "dragapult_ex_las_vegas": {
        "key": "dragapult_ex_las_vegas",
        "label": "Dragapult ex (Las Vegas H-I-J)",
        "short": "Dragapult ex",
        "archetype": "Dragapult ex",
    },
    "n_zoroark_ex": {
        "key": "n_zoroark_ex",
        "label": "N's Zoroark ex (TEF-POR)",
        "short": "N's Zoroark ex",
        "archetype": "N's Zoroark ex",
    },
    "basic_box": {
        "key": "basic_box",
        "label": "Basic Box (Mega Kangaskhan ex)",
        "short": "Basic Box",
        "archetype": "Basic Box (Mega Kangaskhan ex)",
    },
    "slowking": {
        "key": "slowking",
        "label": "Slowking (Seek Inspiration)",
        "short": "Slowking",
        "archetype": "Slowking",
    },
    "mega_excadrill_ex": {
        "key": "mega_excadrill_ex",
        "label": "Mega Excadrill ex (Metang / Genesect)",
        "short": "Mega Excadrill ex",
        "archetype": "Mega Excadrill ex",
    },
    "crustle": {
        "key": "crustle",
        "label": "Crustle (Mysterious Rock Inn Wall)",
        "short": "Crustle",
        "archetype": "Crustle",
    },
    "ogerpon_meganium": {
        "key": "ogerpon_meganium",
        "label": "Ogerpon Meganium (Forest of Vitality)",
        "short": "Ogerpon Meganium",
        "archetype": "Ogerpon Meganium",
    },
    "dragapult_dusknoir": {
        "key": "dragapult_dusknoir",
        "label": "Dragapult Dusknoir (Cursed Blast)",
        "short": "Dragapult Dusknoir",
        "archetype": "Dragapult Dusknoir",
    },
    "dragapult_blaziken": {
        "key": "dragapult_blaziken",
        "label": "Dragapult Blaziken (Seething Spirit)",
        "short": "Dragapult Blaziken",
        "archetype": "Dragapult Blaziken",
    },
    "mega_rayquaza_ex": {
        "key": "mega_rayquaza_ex",
        "label": "Mega Rayquaza ex (Legendary Pyroduct)",
        "short": "Mega Rayquaza ex",
        "archetype": "Mega Rayquaza ex",
    },
    "alakazam_dudunsparce": {
        "key": "alakazam_dudunsparce",
        "label": "Alakazam Dudunsparce (Powerful Hand)",
        "short": "Alakazam Dudunsparce",
        "archetype": "Alakazam Dudunsparce",
    },
    "talonflame_dusknoir": {
        "key": "talonflame_dusknoir",
        "label": "Talonflame Dusknoir (Ignition)",
        "short": "Talonflame Dusknoir",
        "archetype": "Talonflame Dusknoir",
    },
    "hide_n_sneak_dhelmise": {
        "key": "hide_n_sneak_dhelmise",
        "label": "Hide 'n' Sneak (Dhelmise)",
        "short": "Dhelmise",
        "archetype": "Hide 'n' Sneak (Dhelmise)",
    },
    "rockets_honchkrow": {
        "key": "rockets_honchkrow",
        "label": "Team Rocket's Honchkrow",
        "short": "Rocket's Honchkrow",
        "archetype": "Team Rocket's Honchkrow",
    },
    "festival_lead": {
        "key": "festival_lead",
        "label": "Festival Lead (Dipplin / Thwackey)",
        "short": "Festival Lead",
        "archetype": "Festival Lead",
    },
    "mega_sharpedo_ex": {
        "key": "mega_sharpedo_ex",
        "label": "Mega Sharpedo ex (Toxtricity / Pecharunt)",
        "short": "Mega Sharpedo ex",
        "archetype": "Mega Sharpedo ex",
    },
    "cynthias_garchomp_ex": {
        "key": "cynthias_garchomp_ex",
        "label": "Cynthia's Garchomp ex (Roserade)",
        "short": "Cynthia's Garchomp",
        "archetype": "Cynthia's Garchomp ex",
    },
    "ethans_typhlosion": {
        "key": "ethans_typhlosion",
        "label": "Ethan's Typhlosion (Buddy Blast)",
        "short": "Ethan's Typhlosion",
        "archetype": "Ethan's Typhlosion",
    },
    "mega_venusaur_ex": {
        "key": "mega_venusaur_ex",
        "label": "Mega Venusaur ex (Solar Transfer)",
        "short": "Mega Venusaur ex",
        "archetype": "Mega Venusaur ex",
    },
    "mega_starmie_ex": {
        "key": "mega_starmie_ex",
        "label": "Mega Starmie ex (Salvatore / Mega Froslass)",
        "short": "Mega Starmie ex",
        "archetype": "Mega Starmie ex",
    },
}


def _norm_deck_token(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (text or "").lower())


def resolve_deck_key_from_name(
    deck_name: str,
    fallback: str | None = "mega_lucario_hariyama_las_vegas",
) -> str:
    """Resolve a deck key or display name to one of the 21 PLAYABLE_DECKS keys.

    When ``fallback is None`` (strict mode, e.g. CLI arguments), raises
    ``ValueError`` on blank, unmatched, or ambiguous substring inputs.
    """
    raw = (deck_name or "").strip()
    if not raw:
        if fallback is None:
            raise ValueError("Deck name cannot be empty.")
        return fallback
    low = raw.lower()
    norm = _norm_deck_token(raw)

    # 1. Exact match on key, label, archetype, or short name
    for key, meta in PLAYABLE_DECKS.items():
        for field_val in (key, meta["label"], meta["archetype"], meta["short"]):
            if low == field_val.lower() or (norm and norm == _norm_deck_token(field_val)):
                return key

    # 2. Substring match across label / archetype / short / spaced key
    matched_keys: list[tuple[str, int]] = []
    for key, meta in PLAYABLE_DECKS.items():
        candidates = (
            meta["label"].lower(),
            meta["archetype"].lower(),
            meta["short"].lower(),
            key.replace("_", " ").lower(),
        )
        key_best = 0
        for cand in candidates:
            if not cand:
                continue
            if cand in low or low in cand:
                if len(cand) > key_best:
                    key_best = len(cand)
        if key_best > 0:
            matched_keys.append((key, key_best))

    if fallback is None:
        if not matched_keys:
            raise ValueError(
                f"Unknown deck {deck_name!r}. Valid keys: {', '.join(PLAYABLE_DECKS.keys())}"
            )
        if len(matched_keys) > 1:
            cand_list = ", ".join(k for k, _ in matched_keys)
            raise ValueError(
                f"Ambiguous deck {deck_name!r}; matches multiple decks: {cand_list}"
            )
        return matched_keys[0][0]

    if matched_keys:
        best_key = max(matched_keys, key=lambda item: item[1])[0]
        return best_key
    return fallback


def load_config_deck_lines(deck_key: str, deck_file: Path | None = None) -> tuple[list[str], dict[str, int]]:
    """Load a deck from config/decks/*.json into ptcg-engine lines + {card_name: qty} counts."""
    candidates = [deck_file] if deck_file is not None else [
        ROOT / "config" / "decks" / "stage2_matchup.json",
        ROOT / "config" / "decks" / "n_zoroark_ex.json",
        ROOT / "config" / "decks" / "stage4_batch2.json",
        ROOT / "config" / "decks" / "stage4_batch3.json",
        ROOT / "config" / "decks" / "stage4_batch4.json",
        ROOT / "config" / "decks" / "stage4_batch5.json",
        ROOT / "config" / "decks" / "stage4_batch6.json",
        ROOT / "config" / "decks" / "stage4_batch7.json",
    ]
    data = None
    for path in candidates:
        if path and path.exists():
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if deck_key in loaded:
                data = loaded
                break
    if data is None:
        raise KeyError(f"Deck '{deck_key}' not found in config/decks/")
    raw_cards = data[deck_key]["cards"]
    lines: list[str] = []
    counts: dict[str, int] = {}
    for qty, name, set_code, num in raw_cards:
        q = int(qty)
        lines.append(f"{q} {name} {set_code} {num}")
        counts[name] = counts.get(name, 0) + q
    return lines, counts


@dataclass
class HistoryStep:
    action_index: int
    acting_player: int  # 1 or 2
    elapsed_seconds: int
    action_label: str


def _serialize_evolved_recursive(mon_obj: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for prev in getattr(mon_obj, "evolved", []) or []:
        out.append(
            {
                "name": str(getattr(prev, "name", "")),
                "set_name": str(getattr(prev, "set_name", "")),
                "number": str(getattr(prev, "number", "")),
                "evolved_detail": _serialize_evolved_recursive(prev),
            }
        )
    return out


def _serialize_player_public_flags(player_obj: Any) -> dict[str, Any]:
    return {
        "bench_size": int(getattr(player_obj, "benchSize", 5)),
        "first_turn": bool(getattr(player_obj, "firstTurn", False)),
        "supporter_played": bool(getattr(player_obj, "supporterPlayedTurn", False)),
        "energy_played": bool(getattr(player_obj, "energyPlayedTurn", False)),
        "stadium_played": bool(getattr(player_obj, "stadiumPlayedTurn", False)),
        "stadium_used": bool(getattr(player_obj, "stadiumUsedTurn", False)),
        "retreat_used": bool(getattr(player_obj, "retreatTurn", False)),
        "item_locked": bool(getattr(player_obj, "itemLockedTurn", False)),
        "has_pokemon_dead": bool(getattr(player_obj, "hasPokemonDead", False)),
        "team_rocket_ko_last_turn": bool(getattr(player_obj, "team_rocket_ko_last_turn", False)),
        "team_rocket_supporter_played": bool(getattr(player_obj, "team_rocket_supporter_played", False)),
        "proton_used_t0": bool(getattr(player_obj, "_proton_used_t0", False)),
        "fighting_damage_bonus": int(getattr(player_obj, "fighting_damage_bonus", 0)),
        "ex_damage_bonus": int(getattr(player_obj, "ex_damage_bonus", 0)),
        "non_rulebox_damage_bonus": int(getattr(player_obj, "non_rulebox_damage_bonus", 0)),
        "once_used_turn": {
            str(k): bool(v) for k, v in (getattr(player_obj, "onceUsedTurn", {}) or {}).items()
        },
        "once_used_game": {
            str(k): bool(v) for k, v in (getattr(player_obj, "onceUsedGame", {}) or {}).items()
        },
    }


def enrich_obs_from_gamestate(
    obs: dict[str, Any],
    state: Any,
    viewer_id: PlayerId,
) -> dict[str, Any]:
    """Attach strictly public tabletop metadata to a masked observation without leaking hidden cards."""
    viewer = state.player1 if viewer_id == PlayerId.PLAYER1 else state.player2
    opp = state.player2 if viewer_id == PlayerId.PLAYER1 else state.player1

    cur_turn_num = int(getattr(state, "turn_number", obs.get("turn_number", 0)))
    obs["turn_number"] = cur_turn_num
    obs["turn"] = state.turn.name.lower() if state.turn else obs.get("turn")

    obs["self"]["fighting_damage_bonus"] = int(getattr(viewer, "fighting_damage_bonus", 0))
    obs["opponent"]["fighting_damage_bonus"] = int(getattr(opp, "fighting_damage_bonus", 0))

    self_flags = _serialize_player_public_flags(viewer)
    opp_flags = _serialize_player_public_flags(opp)
    obs["self"]["public_flags"] = self_flags
    obs["opponent"]["public_flags"] = opp_flags

    chosen_first = getattr(state, "_chosen_first_player_id", None)
    obs["public_flags"] = {
        "viewer_id": viewer.id.name.lower(),
        "turn_number": cur_turn_num,
        "turn": obs["turn"],
        "turn_order_choosing": bool(getattr(state, "_turn_order_choosing", False)),
        "chosen_first_player": chosen_first.name.lower() if chosen_first is not None else None,
        "team_rocket_ko_last_turn": bool(getattr(viewer, "team_rocket_ko_last_turn", False)),
        "opp_team_rocket_ko_last_turn": bool(getattr(opp, "team_rocket_ko_last_turn", False)),
        "self": self_flags,
        "opponent": opp_flags,
    }

    stadium_detail: list[dict[str, Any]] = []
    for stad_dict, live_stad in zip(obs.get("stadium", []), getattr(state, "stadium", [])):
        played_from = getattr(live_stad, "playedFrom", None)
        pf_str = played_from.name.lower() if played_from is not None else None
        paired = getattr(live_stad, "_paired_half", None)
        paired_info = None
        if paired is not None:
            p_pf = getattr(paired, "playedFrom", None)
            paired_info = {
                "name": str(getattr(paired, "name", "")),
                "set_name": str(getattr(paired, "set_name", "")),
                "number": str(getattr(paired, "number", "")),
                "played_from": p_pf.name.lower() if p_pf is not None else pf_str,
            }
        stad_dict["played_from"] = pf_str
        if paired_info is not None:
            stad_dict["paired_half"] = paired_info
        stadium_detail.append(
            {
                "name": str(getattr(live_stad, "name", "")),
                "set_name": str(getattr(live_stad, "set_name", "")),
                "number": str(getattr(live_stad, "number", "")),
                "played_from": pf_str,
                "paired_half": paired_info,
            }
        )
    obs["stadium_detail"] = stadium_detail

    for side_dict, player_obj in ((obs["self"], viewer), (obs["opponent"], opp)):
        for zone_key, live_list in (("active", player_obj.active), ("bench", player_obj.bench)):
            for mon_dict, live_mon in zip(side_dict.get(zone_key, []), live_list):
                mon_dict["max_hp"] = int(getattr(live_mon, "max_hp", type(live_mon)().hp))
                conds: list[str] = []
                sc_set = getattr(live_mon, "specialConditions", set()) or set()
                is_pois = bool(
                    getattr(live_mon, "_is_poisoned", False) or SpecialCondition.POISONED in sc_set
                )
                if is_pois:
                    conds.append("POISONED")
                for sc in sc_set:
                    cname = getattr(sc, "name", str(sc)).upper()
                    if cname not in conds and cname != "NONE":
                        conds.append(cname)
                single_sc = getattr(live_mon, "specialCondition", None)
                if single_sc is not None and single_sc != SpecialCondition.NONE:
                    sc_name = getattr(single_sc, "name", str(single_sc)).upper()
                    if sc_name not in conds:
                        conds.append(sc_name)

                mon_dict["conditions"] = conds
                mon_dict["_is_poisoned"] = is_pois
                mon_dict["specialConditions"] = sorted(
                    {getattr(sc, "name", str(sc)).upper() for sc in sc_set if sc != SpecialCondition.NONE}
                )
                mon_dict["specialCondition"] = (
                    getattr(single_sc, "name", str(single_sc)).upper()
                    if single_sc is not None and single_sc != SpecialCondition.NONE
                    else None
                )
                lock_turn = getattr(live_mon, "_retreat_locked_turn", None)
                mon_dict["retreat_locked"] = bool(
                    zone_key == "active"
                    and lock_turn is not None
                    and lock_turn >= cur_turn_num
                )
                mon_dict["firstTurnPlayed"] = bool(getattr(live_mon, "firstTurnPlayed", False))
                mon_dict["abilityUsed"] = bool(getattr(live_mon, "abilityUsed", False))
                mon_dict["_retreat_locked_turn"] = lock_turn
                mon_dict["_all_attacks_locked_turn"] = getattr(live_mon, "_all_attacks_locked_turn", None)
                mon_dict["_locked_attack_name"] = getattr(live_mon, "_locked_attack_name", None)
                mon_dict["_locked_attack_turn"] = getattr(live_mon, "_locked_attack_turn", None)
                mon_dict["_protect_amount"] = int(getattr(live_mon, "_protect_amount", 0) or 0)
                mon_dict["_protect_turn"] = getattr(live_mon, "_protect_turn", None)
                mon_dict["_solar_transfer_turn"] = getattr(live_mon, "_solar_transfer_turn", None)
                mon_dict["_solar_transfer_uses"] = int(getattr(live_mon, "_solar_transfer_uses", 0) or 0)
                mon_dict["dig_protected_turn"] = getattr(live_mon, "dig_protected_turn", None)
                mon_dict["evolved_detail"] = _serialize_evolved_recursive(live_mon)

                att_detail: list[dict[str, Any]] = []
                for att in getattr(live_mon, "attachment", []) or []:
                    if isinstance(att, EnergyCard):
                        kind = "energy"
                        provides = [e.name for e in (getattr(att, "provides", []) or [])]
                    elif isinstance(att, ToolCard):
                        kind = "tool"
                        provides = []
                    else:
                        kind = "card"
                        provides = []
                    att_detail.append(
                        {
                            "name": str(getattr(att, "name", "")),
                            "set_name": str(getattr(att, "set_name", "")),
                            "number": str(getattr(att, "number", "")),
                            "kind": kind,
                            "provides": provides,
                        }
                    )
                mon_dict["attachments_detail"] = att_detail
    return obs


class EngineSession:
    """Real PokemonTCG session with masked observations, Coaching-only Undo, and JSON replay."""

    def __init__(
        self,
        deck1_lines: list[str],
        deck2_lines: list[str],
        seed: int = 42,
        mode: str = "coaching",
        clock: MatchClock | None = None,
        deck1_name: str = "Player 1",
        deck2_name: str = "Player 2",
        initial_position_spec: dict[str, Any] | None = None,
    ) -> None:
        if mode not in ("regular", "coaching"):
            raise ValueError(f"mode must be 'regular' or 'coaching', got {mode!r}")
        register_trainer_cards()
        self.deck1_lines = list(deck1_lines)
        self.deck2_lines = list(deck2_lines)
        self.deck1_name = deck1_name
        self.deck2_name = deck2_name
        self.seed = int(seed)
        self.mode = mode
        self.clock = clock if clock is not None else MatchClock()
        self.history: list[HistoryStep] = []
        self.initial_position_spec: dict[str, Any] | None = initial_position_spec

        self.env: PokemonTCG = self._new_env()
        self.last_obs: dict[str, Any] = {}
        self.last_info: dict[str, Any] = {}
        self.done: bool = False
        self.winner: PlayerId | None = None
        self.reset()

    def _new_env(self) -> PokemonTCG:
        return PokemonTCG(
            seed=self.seed,
            deck1=self.deck1_lines,
            deck2=self.deck2_lines,
            record_game=False,
            expose_full_state=False,
        )

    def close(self) -> None:
        old_env = getattr(self, "env", None)
        if old_env is not None:
            old_reducer = getattr(old_env, "reducer", None)
            if old_reducer is not None and hasattr(old_reducer, "close"):
                try:
                    old_reducer.close()
                except Exception:
                    pass

    def reset(self) -> tuple[dict[str, Any], dict[str, Any]]:
        self.close()
        if self.initial_position_spec is not None:
            from src.engine_adapter.position_builder import build_custom_env

            self.env, obs, done, info = build_custom_env(
                self.initial_position_spec,
                self.deck1_lines,
                self.deck2_lines,
                seed=self.seed,
            )
        else:
            self.env = self._new_env()
            obs, _reward, done, info = self.env.reset()
        self.history.clear()
        self.last_obs = obs
        self.last_info = info
        self.done = bool(done)
        self.winner = info.get("winner") if done else None
        return obs, info

    @property
    def acting_player(self) -> PlayerId:
        avail = self.available_actions
        if avail and hasattr(avail[0], "playerId"):
            return avail[0].playerId
        return self.last_info.get("turn") or PlayerId.PLAYER1

    @property
    def available_actions(self):
        return self.last_info.get("raw_available_actions", [])

    @staticmethod
    def _serialize_evolved_recursive(mon_obj: Any) -> list[dict[str, Any]]:
        return _serialize_evolved_recursive(mon_obj)

    @staticmethod
    def _serialize_player_public_flags(player_obj: Any) -> dict[str, Any]:
        return _serialize_player_public_flags(player_obj)

    def observe(self, viewer_id: PlayerId) -> dict[str, Any]:
        """Return strictly masked observation for viewer_id (never exposes hidden opponent cards)."""
        obs = self.env.observe(viewer_id)
        return enrich_obs_from_gamestate(obs, self.env.gamestate, viewer_id)

    def _effective_attack_preview(self, action: Any) -> tuple[int, int, list[str]]:
        src = getattr(action, "source", None)
        tgt = getattr(action, "target", None)
        atk = getattr(action, "attack", None)
        base_dmg = int(getattr(atk, "damage", 0))
        if base_dmg <= 0 or src is None:
            return base_dmg, base_dmg, []

        state = self.env.gamestate
        actor_player = state.player1 if getattr(action, "playerId", None) == PlayerId.PLAYER1 else state.player2
        opp_player = state.player2 if actor_player is state.player1 else state.player1
        mods: list[str] = []

        import ptcg.utils.utils as ptcg_utils
        from ptcg.core.enums import PokemonType, SpecialCondition, Stage
        from src.cards.engine_cards.stage4_batch4 import has_rule_box

        pre_wr = base_dmg
        if tgt in opp_player.active:
            bonus = int(getattr(actor_player, "fighting_damage_bonus", 0))
            if bonus > 0 and getattr(src, "cardType", None) == CardType.FIGHTING:
                pre_wr += bonus
                mods.append(f"+{bonus} Premium Power Pro")

            ex_bonus = int(getattr(actor_player, "ex_damage_bonus", 0))
            if ex_bonus > 0 and getattr(tgt, "pokemonType", None) == PokemonType.EX:
                pre_wr += ex_bonus
                mods.append(f"+{ex_bonus} vs ex")

            nrb_bonus = int(getattr(actor_player, "non_rulebox_damage_bonus", 0))
            if nrb_bonus > 0 and not has_rule_box(src):
                pre_wr += nrb_bonus
                mods.append(f"+{nrb_bonus} Gladion")

            is_poisoned = bool(
                getattr(src, "_is_poisoned", False)
                or any(
                    getattr(c, "name", "") == "POISONED"
                    for c in getattr(src, "specialConditions", set())
                )
            )
            if is_poisoned and not ptcg_utils.is_tools_suppressed(state):
                for att in getattr(src, "attachment", []):
                    pb = int(getattr(att, "poison_damage_bonus", 0))
                    if pb > 0:
                        pre_wr += pb
                        mods.append(f"+{pb} Binding Mochi")

            if (
                not has_rule_box(src)
                and getattr(tgt, "pokemonType", None) == PokemonType.EX
                and not ptcg_utils.is_tools_suppressed(state)
            ):
                for att in getattr(src, "attachment", []):
                    bb = int(getattr(att, "brave_bangle_bonus", 0))
                    if bb > 0:
                        pre_wr += bb
                        mods.append(f"+{bb} Brave Bangle")

            board = list(actor_player.active) + list(actor_player.bench)
            if str(getattr(src, "name", "")).startswith("Cynthia's "):
                rb = sum(int(getattr(m, "cynthia_damage_buff", 0)) for m in board)
                if rb > 0:
                    pre_wr += rb
                    mods.append(f"+{rb} Roserade")
            if getattr(src, "cardType", None) == CardType.FIRE and getattr(src, "stage", Stage.BASIC) != Stage.BASIC:
                vb = sum(int(getattr(m, "fire_evo_damage_buff", 0)) for m in board)
                if vb > 0:
                    pre_wr += vb
                    mods.append(f"+{vb} Victini")

        final_dmg = pre_wr
        atk_name = getattr(atk, "name", "")
        if atk_name != "Cosmic Beam" and tgt is not None:
            src_type = getattr(src, "cardType", None)
            if src_type in getattr(tgt, "weakness", []):
                final_dmg = pre_wr * 2
                mods.append("x2 Weakness")
            elif src_type in getattr(tgt, "resistance", []):
                final_dmg = max(0, pre_wr - 30)
                mods.append("-30 Resistance")

        return base_dmg, final_dmg, mods

    def describe_action(self, action: Any) -> str:
        if type(action).__name__ == "ChooseCardAction":
            chosen = getattr(action, "chosen", [])
            prompt = self.last_info.get("prompt")
            tips_low = str(getattr(prompt, "tips", "") or "").lower()
            if "setup (bench" in tips_low:
                if not chosen:
                    return "Finish Bench Setup (Keep remaining in hand)"
                return "Bench (Setup): " + ", ".join(getattr(c, "name", str(c)) for c in chosen)
            if "put it onto active spot" in tips_low and chosen:
                return "Active (Setup): " + ", ".join(getattr(c, "name", str(c)) for c in chosen)
            if len(chosen) == 1 and (hasattr(chosen[0], "damage_counters") or hasattr(chosen[0], "copied_attack") or hasattr(chosen[0], "mode_key")):
                return str(chosen[0].name)
        if hasattr(action, "to_nl"):
            try:
                base_label = str(action.to_nl())
                if type(action).__name__ == "AttackAction":
                    base_dmg, final_dmg, mods = self._effective_attack_preview(action)
                    if mods:
                        detail = f"for {final_dmg} damage (base {base_dmg}, {', '.join(mods)})"
                        token = f"for {base_dmg} damage"
                        if token in base_label:
                            return base_label.replace(token, detail, 1)
                        return f"{base_label} -> {final_dmg} dmg ({', '.join(mods)})"
                return base_label
            except Exception:
                pass
        cls_name = type(action).__name__
        if cls_name == "ChooseCardAction":
            chosen = getattr(action, "chosen", [])
            prompt = self.last_info.get("prompt")
            if getattr(prompt, "hidden", False) or "prize" in str(getattr(prompt, "tips", "")).lower():
                return f"Choose {len(chosen)} hidden card(s)"
            if not chosen:
                return "Choose 0 cards (decline/finish)"
            return "Choose: " + ", ".join(getattr(c, "name", str(c)) for c in chosen)
        src = getattr(action, "source", None)
        src_name = getattr(src, "name", type(src).__name__ if src is not None else "")
        if cls_name == "AttackAction":
            atk = getattr(action, "attack", None)
            atk_name = getattr(atk, "name", "Attack")
            dmg = getattr(atk, "damage", 0)
            return f"Attack: {src_name} uses {atk_name} ({dmg} dmg)"
        if cls_name == "UseAbilityAction":
            ab = getattr(action, "ability", None)
            return f"Ability: {src_name} - {getattr(ab, 'name', 'Ability')}"
        if cls_name == "PlayPokemonAction":
            pos = getattr(action, "position", "")
            pos_str = getattr(pos, "name", str(pos))
            return f"Play {src_name} to {pos_str}"
        if cls_name == "EvolvePokemonAction":
            tgt = getattr(action, "target", None)
            return f"Evolve {getattr(tgt, 'name', '')} -> {src_name}"
        if cls_name == "AttachEnergyAction":
            tgt = getattr(action, "target", None)
            return f"Attach {src_name} to {getattr(tgt, 'name', '')}"
        if cls_name == "UseToolAction":
            tgt = getattr(action, "target", None)
            return f"Attach Tool {src_name} to {getattr(tgt, 'name', '')}"
        if cls_name == "RetreatAction":
            tgt = getattr(action, "target", None)
            return f"Retreat {getattr(tgt, 'name', 'Active')}"
        if cls_name == "PassTurn":
            return "Pass Turn"
        return f"{cls_name}: {src_name}"

    def step_index(self, action_index: int, elapsed_seconds: int = 0) -> tuple[dict[str, Any], bool, dict[str, Any]]:
        if self.done:
            raise RuntimeError("Game is already finished.")
        avail = self.available_actions
        if action_index < 0 or action_index >= len(avail):
            raise IndexError(f"Action index {action_index} out of range (0..{len(avail) - 1})")

        action = avail[action_index]
        actor = self.acting_player
        actor_num = 1 if actor == PlayerId.PLAYER1 else 2
        prev_turn_num = self.last_obs.get("turn_number", 0)
        label = self.describe_action(action)

        obs, _reward, done, info = self.env.step(action)
        self.history.append(
            HistoryStep(
                action_index=action_index,
                acting_player=actor_num,
                elapsed_seconds=max(0, int(elapsed_seconds)),
                action_label=label,
            )
        )
        self.clock.tick(actor_num, elapsed_seconds)
        if obs.get("turn_number", 0) > prev_turn_num and self.clock.time_called:
            self.clock.end_overtime_turn()

        self.last_obs = obs
        self.last_info = info
        self.done = bool(done) or self.clock.is_draw_by_time
        self.winner = info.get("winner") if done else None
        return obs, self.done, info

    def _replay_from_history(self, steps: list[HistoryStep]) -> None:
        fresh_clock = MatchClock(
            total_seconds=self.clock.total_seconds,
            overtime_limit_seconds=self.clock.overtime_limit_seconds,
            extra_turns_on_time=self.clock.extra_turns_on_time,
        )
        self.clock = fresh_clock
        self.reset()
        for step in steps:
            self.step_index(step.action_index, elapsed_seconds=step.elapsed_seconds)

    def undo_last(self, steps: int = 1) -> HistoryStep | None:
        """Revert the last N actions via deterministic seed replay (Coaching Mode only)."""
        if self.mode != "coaching":
            raise PermissionError("Undo is allowed in Coaching Mode only.")
        if not self.history or steps <= 0:
            return None
        popped = self.history[-1]
        keep = self.history[: max(0, len(self.history) - steps)]
        self._replay_from_history(keep)
        return popped

    def undo_to_player_turn(self, player_id: PlayerId) -> bool:
        """In Coaching Mode, revert back to just before `player_id`'s previous decision."""
        if self.mode != "coaching":
            raise PermissionError("Undo is allowed in Coaching Mode only.")
        target_num = 1 if player_id == PlayerId.PLAYER1 else 2
        idx = len(self.history) - 1
        while idx >= 0 and self.history[idx].acting_player != target_num:
            idx -= 1
        if idx < 0:
            return False
        self._replay_from_history(self.history[:idx])
        return True

    def export_replay(self) -> dict[str, Any]:
        return {
            "seed": self.seed,
            "mode": self.mode,
            "deck1_name": self.deck1_name,
            "deck2_name": self.deck2_name,
            "deck1_lines": self.deck1_lines,
            "deck2_lines": self.deck2_lines,
            "winner": self.winner.name if self.winner else None,
            "clock_remaining": self.clock.format_remaining(),
            "initial_position_spec": self.initial_position_spec,
            "steps": [
                {
                    "action_index": s.action_index,
                    "acting_player": s.acting_player,
                    "elapsed_seconds": s.elapsed_seconds,
                    "action_label": s.action_label,
                }
                for s in self.history
            ],
        }

    @classmethod
    def load_replay(cls, payload: dict[str, Any]) -> "EngineSession":
        session = cls(
            deck1_lines=payload["deck1_lines"],
            deck2_lines=payload["deck2_lines"],
            seed=int(payload["seed"]),
            mode=str(payload.get("mode", "coaching")),
            deck1_name=str(payload.get("deck1_name", "Player 1")),
            deck2_name=str(payload.get("deck2_name", "Player 2")),
            initial_position_spec=payload.get("initial_position_spec"),
        )
        for s in payload.get("steps", []):
            session.step_index(int(s["action_index"]), elapsed_seconds=int(s.get("elapsed_seconds", 0)))
        return session


@dataclass
class BestOfThreeMatch:
    """Official TPCi Bo3 match manager sharing one 50-minute MatchClock across up to 3 games."""
    deck1_lines: list[str]
    deck2_lines: list[str]
    base_seed: int = 100
    mode: str = "regular"
    deck1_name: str = "Player 1"
    deck2_name: str = "Player 2"
    clock: MatchClock = field(default_factory=MatchClock)
    p1_wins: int = 0
    p2_wins: int = 0
    ties: int = 0
    game_number: int = 0

    @property
    def is_match_over(self) -> bool:
        return self.p1_wins >= 2 or self.p2_wins >= 2 or self.clock.is_draw_by_time

    @property
    def match_winner(self) -> str:
        if self.p1_wins > self.p2_wins and (self.p1_wins >= 2 or self.clock.is_draw_by_time):
            return self.deck1_name
        if self.p2_wins > self.p1_wins and (self.p2_wins >= 2 or self.clock.is_draw_by_time):
            return self.deck2_name
        if self.is_match_over:
            return "TIE"
        return "IN_PROGRESS"

    def start_next_game(self) -> EngineSession:
        if self.is_match_over:
            raise RuntimeError(f"Match already complete: {self.match_winner}")
        self.game_number += 1
        return EngineSession(
            deck1_lines=self.deck1_lines,
            deck2_lines=self.deck2_lines,
            seed=self.base_seed + self.game_number * 1009,
            mode=self.mode,
            clock=self.clock,
            deck1_name=self.deck1_name,
            deck2_name=self.deck2_name,
        )

    def record_game_result(self, session: EngineSession) -> None:
        if session.winner == PlayerId.PLAYER1:
            self.p1_wins += 1
        elif session.winner == PlayerId.PLAYER2:
            self.p2_wins += 1
        else:
            self.ties += 1
