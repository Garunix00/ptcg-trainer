from __future__ import annotations

import copy
import random
import sys
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any, Sequence

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "external" / "ptcg-engine" / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "external" / "ptcg-engine" / "src"))

from ptcg.core.card import Card, EnergyCard, PokemonCard, StadiumCard, ToolCard
from ptcg.core.card_registry import registry
from ptcg.core.deck import Deck
from ptcg.core.enums import (
    CardPosition,
    CardType,
    PlayerId,
    PokemonPosition,
    SpecialCondition,
    Stage,
)
from ptcg.core.envs import PokemonTCG
from ptcg.core.player import Player
from ptcg.core.state import State
from ptcg.utils.checker import StateCheckError
from ptcg.utils.load_deck import load_deck

from src.cards.engine_cards.stage2_batch3 import apply_gravity_mountain_to_pokemon
from src.cards.engine_cards.stage4_batch2 import sync_area_zero_bench_sizes
from src.cards.engine_cards.stage4_batch3 import (
    sync_festival_grounds_status,
    sync_meganium_wild_growth,
)
from src.cards.engine_cards.stage4_batch5 import (
    _rebuild_mon_energy,
    sync_ignition_energy,
)
from src.cards.engine_cards.stage4_batch7 import sync_neo_upper_and_bubbly
from src.cards.plugin_loader import register_trainer_cards
from src.cards.registry_bridge import normalize_engine_id

_ENERGY_FALLBACK_IDS: dict[str, str] = {
    "grass energy": "SVE-001",
    "fire energy": "SVE-002",
    "water energy": "SVE-003",
    "lightning energy": "SVE-004",
    "psychic energy": "SVE-005",
    "fighting energy": "SVE-006",
    "darkness energy": "SVE-007",
    "dark energy": "SVE-007",
    "metal energy": "SVE-008",
}


def _norm_name(name: str) -> str:
    raw = unicodedata.normalize("NFKD", str(name or "")).encode("ascii", "ignore").decode("ascii")
    cleaned = " ".join(raw.strip().lower().split())
    if cleaned.startswith("basic ") and cleaned.endswith(" energy"):
        cleaned = cleaned.removeprefix("basic ").strip()
    return cleaned


def _norm_num(number: Any) -> str:
    raw = str(number or "").strip()
    if raw.isdigit():
        return str(int(raw))
    return raw.upper()


def _card_key(card_or_dict: Any) -> tuple[str, str, str]:
    if isinstance(card_or_dict, dict):
        name = str(card_or_dict.get("name", ""))
        set_name = str(card_or_dict.get("set_name", "")).strip().upper()
        number = _norm_num(card_or_dict.get("number", ""))
    else:
        name = str(getattr(card_or_dict, "name", ""))
        set_name = str(getattr(card_or_dict, "set_name", "")).strip().upper()
        number = _norm_num(getattr(card_or_dict, "number", ""))
    return (_norm_name(name), set_name, number)


def _instantiate_fallback(card_spec: dict[str, Any] | str) -> Card:
    register_trainer_cards()
    if isinstance(card_spec, str):
        name, set_name, number = card_spec, "", ""
    else:
        name = str(card_spec.get("name", ""))
        set_name = str(card_spec.get("set_name", "")).strip().upper()
        number = str(card_spec.get("number", "")).strip()

    if set_name and number:
        norm_id = normalize_engine_id(set_name, number)
        cls = registry.get(norm_id)
        if cls is not None:
            return cls()
        cls, _ = registry.resolve(set_name, number, card_name=name)
        if cls is not None:
            return cls()

    norm = _norm_name(name)
    if norm in _ENERGY_FALLBACK_IDS:
        cls = registry.get(_ENERGY_FALLBACK_IDS[norm])
        if cls is not None:
            return cls()

    matches = registry.get_by_name(name)
    if matches:
        return matches[0]()
    for cid in list(getattr(registry, "_cards", {}).keys()):
        cls = registry.get(cid)
        try:
            inst = cls()
            if _norm_name(getattr(inst, "name", "")) == norm:
                return inst
        except Exception:
            continue
    raise ValueError(f"Cannot instantiate fallback card for {card_spec!r}")


def _pull_card_from_pool(pool: list[Card], card_spec: dict[str, Any] | str) -> Card:
    """Subtract a matching card from `pool` preferring exact (set_name, number) before name fallback."""
    if isinstance(card_spec, str):
        t_name = _norm_name(card_spec)
        t_set = ""
        t_num = ""
    else:
        t_name = _norm_name(str(card_spec.get("name", "")))
        t_set = str(card_spec.get("set_name", "")).strip().upper()
        t_num = _norm_num(card_spec.get("number", ""))

    # 1. Exact (set_name, number) AND normalized name
    if t_set and t_num:
        for idx, card in enumerate(pool):
            c_name, c_set, c_num = _card_key(card)
            if c_set == t_set and c_num == t_num and (not t_name or c_name == t_name):
                return pool.pop(idx)
        # 2. Exact (set_name, number) even if display alias differs (e.g. Basic Fighting Energy vs Fighting Energy)
        for idx, card in enumerate(pool):
            _c_name, c_set, c_num = _card_key(card)
            if c_set == t_set and c_num == t_num:
                return pool.pop(idx)

    # 3. Normalized name match
    if t_name:
        for idx, card in enumerate(pool):
            c_name, _c_set, _c_num = _card_key(card)
            if c_name == t_name:
                return pool.pop(idx)

    # 4. Template fallback (should only fire if discard_pokemon omitted a card or custom position altered counts)
    return _instantiate_fallback(card_spec)


def _rehydrate_evolved_recursive(mon_dict: dict[str, Any], pool: list[Card]) -> list[Card]:
    """Recursively restore mon.evolved chain (Stage 1 -> Stage 0 Basic) from `evolved_detail` or `evolved`."""
    detail_list = mon_dict.get("evolved_detail")
    if isinstance(detail_list, list) and detail_list:
        out: list[Card] = []
        for sub_spec in detail_list:
            prev = _pull_card_from_pool(pool, sub_spec)
            if isinstance(prev, PokemonCard):
                prev.evolved = _rehydrate_evolved_recursive(sub_spec, pool)
            out.append(prev)
        return out

    flat_names = mon_dict.get("evolved") or []
    out_flat: list[Card] = []
    for name in flat_names:
        prev = _pull_card_from_pool(pool, {"name": str(name)})
        if isinstance(prev, PokemonCard):
            prev.evolved = []
        out_flat.append(prev)
    return out_flat


def _parse_energy_provides(names: list[str]) -> list[CardType]:
    out: list[CardType] = []
    for raw in names:
        key = str(raw or "").strip().upper()
        if not key:
            continue
        if key in CardType.__members__:
            out.append(CardType[key])
            continue
        low = key.lower()
        for ct in CardType:
            if ct.name.lower() == low or ct.name.lower().startswith(low[:4]):
                out.append(ct)
                break
    return out


def _apply_special_conditions(mon: PokemonCard, mon_dict: dict[str, Any]) -> None:
    sc_set: set[SpecialCondition] = set()
    for raw_list_key in ("specialConditions", "conditions"):
        for item in mon_dict.get(raw_list_key) or []:
            cname = str(item or "").strip().upper()
            if cname and cname != "NONE" and cname in SpecialCondition.__members__:
                sc_set.add(SpecialCondition[cname])

    single_raw = mon_dict.get("specialCondition")
    single_sc = None
    if single_raw:
        sname = str(single_raw).strip().upper()
        if sname in SpecialCondition.__members__ and sname != "NONE":
            single_sc = SpecialCondition[sname]
            sc_set.add(single_sc)

    is_poisoned = bool(mon_dict.get("_is_poisoned", False) or SpecialCondition.POISONED in sc_set)
    if is_poisoned:
        sc_set.add(SpecialCondition.POISONED)

    mon.specialConditions = sc_set
    mon._is_poisoned = is_poisoned
    if single_sc is not None:
        mon.specialCondition = single_sc
    elif sc_set:
        # Prefer primary status if present
        ordered = [
            SpecialCondition.ASLEEP,
            SpecialCondition.PARALYZED,
            SpecialCondition.CONFUSED,
            SpecialCondition.BURNED,
            SpecialCondition.POISONED,
        ]
        mon.specialCondition = next((c for c in ordered if c in sc_set), next(iter(sc_set)))
    else:
        mon.specialCondition = SpecialCondition.NONE


def _rehydrate_pokemon(
    mon_dict: dict[str, Any],
    pool: list[Card],
    is_active: bool,
    slot_index: int,
    has_gravity_mountain: bool,
) -> PokemonCard:
    mon = _pull_card_from_pool(pool, mon_dict)
    if not isinstance(mon, PokemonCard):
        raise ValueError(f"Expected PokemonCard for {mon_dict.get('name')!r}, got {type(mon).__name__}")

    mon.position = PokemonPosition.ACTIVE if is_active else PokemonPosition.BENCH
    mon.cardPosition = CardPosition.ACTIVE if is_active else CardPosition.BENCH
    mon.index = slot_index
    mon.energy = []
    mon.attachment = []
    mon.evolved = _rehydrate_evolved_recursive(mon_dict, pool)

    att_pos = CardPosition.ACTIVE_ATTACHMENT if is_active else CardPosition.BENCH_ATTACHMENT
    att_detail = mon_dict.get("attachments_detail")
    if isinstance(att_detail, list):
        for att_spec in att_detail:
            att = _pull_card_from_pool(pool, att_spec)
            att.cardPosition = att_pos
            att.index = slot_index
            if isinstance(att, EnergyCard):
                raw_prov = att_spec.get("provides") or []
                parsed = _parse_energy_provides(raw_prov)
                if parsed:
                    att.provides = parsed
            elif isinstance(att, ToolCard):
                att.hasAttached = True
                att.attachedTo = [mon]
            mon.attachment.append(att)
    else:
        for e_name in mon_dict.get("energy") or []:
            e_spec = {"name": f"{e_name} Energy"}
            att = _pull_card_from_pool(pool, e_spec)
            att.cardPosition = att_pos
            att.index = slot_index
            mon.attachment.append(att)
        for t_name in mon_dict.get("tool") or []:
            att = _pull_card_from_pool(pool, {"name": str(t_name)})
            att.cardPosition = att_pos
            att.index = slot_index
            if isinstance(att, ToolCard):
                att.hasAttached = True
                att.attachedTo = [mon]
            mon.attachment.append(att)

    # Gravity Mountain: set _gravity_mountain_applied without double-subtracting 30 from obs.max_hp
    printed_hp = int(getattr(type(mon)(), "hp", getattr(mon, "hp", 100)))
    obs_max_hp = mon_dict.get("max_hp")
    if obs_max_hp is not None:
        target_max_hp = int(obs_max_hp)
    else:
        target_max_hp = printed_hp

    if has_gravity_mountain and getattr(mon, "stage", Stage.BASIC) == Stage.STAGE_2:
        mon._gravity_mountain_applied = True
        if obs_max_hp is None:
            apply_gravity_mountain_to_pokemon(mon)
        else:
            mon.max_hp = target_max_hp
    else:
        mon._gravity_mountain_applied = False
        mon.max_hp = target_max_hp

    mon.hp = max(0, int(mon_dict.get("hp", mon.max_hp)))
    _apply_special_conditions(mon, mon_dict)

    mon.firstTurnPlayed = bool(mon_dict.get("firstTurnPlayed", False))
    if hasattr(mon, "abilityUsed") and getattr(mon, "ability", None):
        mon.abilityUsed = bool(mon_dict.get("abilityUsed", False))
    for opt_attr, default_val in (
        ("_retreat_locked_turn", None),
        ("_all_attacks_locked_turn", None),
        ("_locked_attack_name", None),
        ("_locked_attack_turn", None),
        ("_protect_turn", None),
        ("_solar_transfer_turn", None),
        ("dig_protected_turn", None),
    ):
        val = mon_dict.get(opt_attr, default_val)
        if val is not None or hasattr(mon, opt_attr):
            setattr(mon, opt_attr, val)
    for int_attr in ("_protect_amount", "_solar_transfer_uses"):
        ival = int(mon_dict.get(int_attr, 0) or 0)
        if ival > 0 or hasattr(mon, int_attr):
            setattr(mon, int_attr, ival)
    return mon


def _reconcile_discard_surplus(player: Player, pool: list[Card], needed_hidden: int) -> None:
    """Reconcile hidden pool surplus caused by non-recursive ptcg.utils.discard_pokemon on Stage 2 KOs."""
    if len(pool) <= needed_hidden:
        return

    # Pass 1: pull unaccounted pre-evolutions matching evolved Pokemon already in discard
    changed = True
    while len(pool) > needed_hidden and changed:
        changed = False
        needed_names: list[str] = []
        for dc in player.discard:
            if isinstance(dc, PokemonCard):
                for pre_name in getattr(dc, "evolveFrom", []) or []:
                    needed_names.append(_norm_name(pre_name))
        for pre_norm in needed_names:
            if len(pool) <= needed_hidden:
                break
            for idx, card in enumerate(pool):
                if isinstance(card, PokemonCard) and _norm_name(card.name) == pre_norm:
                    reconciled = pool.pop(idx)
                    reconciled.cardPosition = CardPosition.DISCARD
                    player.discard.append(reconciled)
                    changed = True
                    break

    # Pass 2: if excess still remains, trim surplus Basics/pre-evos into discard to preserve exact deck/prize counts
    while len(pool) > needed_hidden:
        idx_basic = next(
            (i for i, c in enumerate(pool) if isinstance(c, PokemonCard) and c.stage == Stage.BASIC),
            0,
        )
        extra = pool.pop(idx_basic)
        extra.cardPosition = CardPosition.DISCARD
        player.discard.append(extra)


def _apply_player_public_flags(player: Player, side_obs: dict[str, Any], top_flags: dict[str, Any], is_self: bool) -> None:
    sub_key = "self" if is_self else "opponent"
    flags = side_obs.get("public_flags") or top_flags.get(sub_key) or {}
    if not flags:
        player.fighting_damage_bonus = int(side_obs.get("fighting_damage_bonus", 0))
        if is_self and "team_rocket_ko_last_turn" in top_flags:
            player.team_rocket_ko_last_turn = bool(top_flags["team_rocket_ko_last_turn"])
        elif (not is_self) and "opp_team_rocket_ko_last_turn" in top_flags:
            player.team_rocket_ko_last_turn = bool(top_flags["opp_team_rocket_ko_last_turn"])
        return

    player.benchSize = int(flags.get("bench_size", 5))
    player.firstTurn = bool(flags.get("first_turn", False))
    player.supporterPlayedTurn = bool(flags.get("supporter_played", False))
    player.energyPlayedTurn = bool(flags.get("energy_played", False))
    player.stadiumPlayedTurn = bool(flags.get("stadium_played", False))
    player.stadiumUsedTurn = bool(flags.get("stadium_used", False))
    player.retreatTurn = bool(flags.get("retreat_used", False))
    player.itemLockedTurn = bool(flags.get("item_locked", False))
    player.hasPokemonDead = bool(flags.get("has_pokemon_dead", False))
    player.team_rocket_ko_last_turn = bool(flags.get("team_rocket_ko_last_turn", False))
    player.team_rocket_supporter_played = bool(flags.get("team_rocket_supporter_played", False))
    player._proton_used_t0 = bool(flags.get("proton_used_t0", False))
    player.fighting_damage_bonus = int(flags.get("fighting_damage_bonus", side_obs.get("fighting_damage_bonus", 0)))
    player.ex_damage_bonus = int(flags.get("ex_damage_bonus", 0))
    player.non_rulebox_damage_bonus = int(flags.get("non_rulebox_damage_bonus", 0))

    once_turn = flags.get("once_used_turn")
    if isinstance(once_turn, dict):
        player.onceUsedTurn.update({str(k): bool(v) for k, v in once_turn.items()})
    once_game = flags.get("once_used_game")
    if isinstance(once_game, dict):
        player.onceUsedGame.update({str(k): bool(v) for k, v in once_game.items()})


def _reindex_player(player: Player) -> None:
    zone_map = [
        ("active", CardPosition.ACTIVE),
        ("bench", CardPosition.BENCH),
        ("hand", CardPosition.HAND),
        ("left", CardPosition.LEFT),
        ("discard", CardPosition.DISCARD),
        ("prize", CardPosition.PRIZE),
        ("lostZone", CardPosition.LOSTZONE),
    ]
    for attr, cpos in zone_map:
        cards = getattr(player, attr)
        for idx, card in enumerate(cards, 1):
            card.cardPosition = cpos
            card.index = idx
            if attr == "active":
                card.position = PokemonPosition.ACTIVE
                for att in getattr(card, "attachment", []):
                    att.cardPosition = CardPosition.ACTIVE_ATTACHMENT
                    att.index = idx
                    if isinstance(att, ToolCard):
                        att.hasAttached = True
                        att.attachedTo = [card]
            elif attr == "bench":
                card.position = PokemonPosition.BENCH
                for att in getattr(card, "attachment", []):
                    att.cardPosition = CardPosition.BENCH_ATTACHMENT
                    att.index = idx
                    if isinstance(att, ToolCard):
                        att.hasAttached = True
                        att.attachedTo = [card]


def _resume_game_loop(env: PokemonTCG):
    """Generator matching PokemonTCG._game_loop() starting directly at the live turn decision."""
    action = yield env._yield_initial_state()
    while True:
        action = env._validate_action(action)
        env._log_action(action)
        yield from env._execute_action(action)
        obs, reward, done, info = env._prepare_step_result()
        if done:
            env._handle_game_end(info)
        else:
            env.state_checker.check(env.gamestate)
        action = yield (obs, reward, done, info)


def close_sim_env(env: PokemonTCG | None) -> None:
    """Safely close generator reducer on a simulated PokemonTCG environment."""
    if env is None:
        return
    reducer = getattr(env, "reducer", None)
    if reducer is not None and hasattr(reducer, "close"):
        try:
            reducer.close()
        except Exception:
            pass
    env.reducer = None


_DECK_TEMPLATE_CACHE: dict[tuple[str, ...], list[tuple[type[Card], int]]] = {}


def _build_cached_deck(deck_lines: list[str]) -> Deck:
    """Instantiate fresh Card instances from a cached compiled decklist template."""
    key = tuple(deck_lines)
    spec = _DECK_TEMPLATE_CACHE.get(key)
    if spec is None:
        deck_obj = load_deck(deck_lines)
        deck_obj.validate()
        grouped: list[tuple[type[Card], int]] = []
        for card in deck_obj.cards:
            cls = type(card)
            if grouped and grouped[-1][0] is cls:
                grouped[-1] = (cls, grouped[-1][1] + 1)
            else:
                grouped.append((cls, 1))
        if len(_DECK_TEMPLATE_CACHE) < 128:
            _DECK_TEMPLATE_CACHE[key] = grouped
        return deck_obj
    return Deck([cls() for cls, cnt in spec for _ in range(cnt)])


def build_belief_world(
    obs: dict[str, Any],
    self_deck_lines: list[str],
    opp_deck_lines: list[str],
    seed: int = 42,
) -> PokemonTCG:
    """Reconstruct a valid, playable simulated PokemonTCG world strictly from a masked `obs`.

    Hidden opponent hand, deck, and prize cards are sampled consistently from the remaining
    cards after subtracting all public board/discard/stadium/lost-zone cards.
    """
    register_trainer_cards()
    viewer_is_p1 = str(obs.get("viewer", "player1")).lower() != "player2"

    deck1_lines = list(self_deck_lines) if viewer_is_p1 else list(opp_deck_lines)
    deck2_lines = list(opp_deck_lines) if viewer_is_p1 else list(self_deck_lines)

    env = PokemonTCG(
        seed=int(seed),
        deck1=deck1_lines,
        deck2=deck2_lines,
        record_game=False,
        expose_full_state=False,
    )
    deck1_obj = _build_cached_deck(deck1_lines)
    deck2_obj = _build_cached_deck(deck2_lines)

    p1 = Player(deck1_obj)
    p2 = Player(deck2_obj)
    p1.id = PlayerId.PLAYER1
    p2.id = PlayerId.PLAYER2

    pool1 = list(deck1_obj.cards)
    pool2 = list(deck2_obj.cards)
    for pl in (p1, p2):
        pl.active = []
        pl.bench = []
        pl.hand = []
        pl.prize = []
        pl.left = []
        pl.discard = []
        pl.lostZone = []

    state = State(
        p1,
        p2,
        rng=random.Random(int(seed)),
        invalid_action_policy=env.invalid_action_policy,
        expose_full_state=False,
    )
    env.gamestate = state
    env.rng = state.rng
    env.winner = None
    env.cur_available_actions = []
    env.recorder = None  # type: ignore
    env.start_stage = False

    self_player = p1 if viewer_is_p1 else p2
    opp_player = p2 if viewer_is_p1 else p1
    pool_self = pool1 if viewer_is_p1 else pool2
    pool_opp = pool2 if viewer_is_p1 else pool1

    # 1. Stadium (and paired half for Legendary Pyroduct DLR-094/095)
    stad_specs = obs.get("stadium_detail") or obs.get("stadium") or []
    state.stadium = []
    has_gravity_mountain = False
    for s_spec in stad_specs[:1]:
        pf = str(s_spec.get("played_from") or "").lower()
        if pf == "player1":
            owner_pool, owner_id = pool1, PlayerId.PLAYER1
        elif pf == "player2":
            owner_pool, owner_id = pool2, PlayerId.PLAYER2
        else:
            owner_pool, owner_id = pool_self, self_player.id

        stad_card = _pull_card_from_pool(owner_pool, s_spec)
        if not isinstance(stad_card, StadiumCard):
            stad_card = _instantiate_fallback(s_spec)
        stad_card.cardPosition = CardPosition.STADIUM
        stad_card.playedFrom = owner_id

        paired_spec = s_spec.get("paired_half")
        if isinstance(paired_spec, dict):
            p_pf = str(paired_spec.get("played_from") or pf).lower()
            p_pool = pool1 if p_pf == "player1" else (pool2 if p_pf == "player2" else owner_pool)
            partner = _pull_card_from_pool(p_pool, paired_spec)
            partner.cardPosition = CardPosition.STADIUM
            partner.playedFrom = PlayerId.PLAYER1 if p_pf == "player1" else (PlayerId.PLAYER2 if p_pf == "player2" else owner_id)
            stad_card._paired_half = partner

        state.stadium.append(stad_card)
        if _norm_name(stad_card.name) == "gravity mountain":
            has_gravity_mountain = True

    self_obs = obs["self"]
    opp_obs = obs["opponent"]

    # 2. Active & Bench Pokemon (with recursive evolved + attachments_detail)
    for player_obj, pool_ref, side_obs in (
        (self_player, pool_self, self_obs),
        (opp_player, pool_opp, opp_obs),
    ):
        for idx, mon_dict in enumerate(side_obs.get("active") or [], 1):
            player_obj.active.append(
                _rehydrate_pokemon(mon_dict, pool_ref, True, idx, has_gravity_mountain)
            )
        for idx, mon_dict in enumerate(side_obs.get("bench") or [], 1):
            player_obj.bench.append(
                _rehydrate_pokemon(mon_dict, pool_ref, False, idx, has_gravity_mountain)
            )

    # 3. Exact ordered self.hand
    for c_dict in self_obs.get("hand") or []:
        self_player.hand.append(_pull_card_from_pool(pool_self, c_dict))

    # 4. Public Discard & Lost Zone
    for player_obj, pool_ref, side_obs in (
        (self_player, pool_self, self_obs),
        (opp_player, pool_opp, opp_obs),
    ):
        for c_dict in side_obs.get("discard") or []:
            player_obj.discard.append(_pull_card_from_pool(pool_ref, c_dict))
        for c_dict in side_obs.get("lost_zone") or []:
            player_obj.lostZone.append(_pull_card_from_pool(pool_ref, c_dict))

    # 5. Reconcile Stage-0 discard surplus & deal hidden zones
    rng_hidden = random.Random(int(seed) + 131)
    for player_obj, pool_ref, side_obs, is_opp in (
        (self_player, pool_self, self_obs, False),
        (opp_player, pool_opp, opp_obs, True),
    ):
        target_deck = max(0, int(side_obs.get("deck_count", 0)))
        target_prize = max(0, int(side_obs.get("prize_count", 0)))
        target_opp_hand = max(0, int(side_obs.get("hand_count", 0))) if is_opp else 0
        needed_hidden = target_deck + target_prize + target_opp_hand

        _reconcile_discard_surplus(player_obj, pool_ref, needed_hidden)
        rng_hidden.shuffle(pool_ref)

        for _ in range(min(target_prize, len(pool_ref))):
            player_obj.prize.append(pool_ref.pop())
        if is_opp:
            for _ in range(min(target_opp_hand, len(pool_ref))):
                player_obj.hand.append(pool_ref.pop())
        while pool_ref and len(player_obj.left) < target_deck:
            player_obj.left.append(pool_ref.pop())
        # If any stragglers remain due to unusual spec, keep in deck
        if pool_ref:
            player_obj.left.extend(pool_ref)
            pool_ref.clear()

    # 6. Public Turn & Player Flags
    top_flags = obs.get("public_flags") or {}
    turn_str = str(obs.get("turn") or top_flags.get("turn") or ("player1" if viewer_is_p1 else "player2")).lower()
    state.turn = PlayerId.PLAYER2 if turn_str == "player2" else PlayerId.PLAYER1
    state.turn_number = int(obs.get("turn_number", top_flags.get("turn_number", 1)))
    state._turn_order_choosing = bool(top_flags.get("turn_order_choosing", False))
    cf = top_flags.get("chosen_first_player")
    if cf == "player1":
        state._chosen_first_player_id = PlayerId.PLAYER1
    elif cf == "player2":
        state._chosen_first_player_id = PlayerId.PLAYER2

    _apply_player_public_flags(self_player, self_obs, top_flags, is_self=True)
    _apply_player_public_flags(opp_player, opp_obs, top_flags, is_self=False)

    # 7. Sync dynamic abilities/energies BEFORE rebuilding mon.energy!
    sync_area_zero_bench_sizes(state)
    sync_meganium_wild_growth(state)
    sync_ignition_energy(state)
    sync_neo_upper_and_bubbly(state)
    sync_festival_grounds_status(state)

    for mon in list(p1.active) + list(p1.bench) + list(p2.active) + list(p2.bench):
        _rebuild_mon_energy(mon)

    _reindex_player(p1)
    _reindex_player(p2)

    try:
        env.state_checker.check(state)
    except StateCheckError as exc:
        raise ValueError(f"Belief world StateChecker validation failed: {exc}") from exc

    env.reducer = _resume_game_loop(env)
    result = env.reducer.send(None)
    env._remember_available_actions(result)
    return env


def clone_sim_env(env: PokemonTCG, seed: int | None = None) -> PokemonTCG:
    """Fast trimmed deep-copy of a main-phase simulated PokemonTCG environment."""
    gs = env.gamestate
    if getattr(gs, "is_choosing_card", False):
        raise RuntimeError("clone_sim_env cannot clone mid-prompt while is_choosing_card=True")

    # Temporarily detach heavy history buffers so deepcopy skips dead card graphs
    saved_actions_buf = gs.actions_buffer
    saved_last_opp = gs.last_turn_opponent_actions
    saved_auto = gs.auto_events
    saved_p1_cur = gs.player1.current_turn_actions
    saved_p1_hist = gs.player1.turn_action_history
    saved_p2_cur = gs.player2.current_turn_actions
    saved_p2_hist = gs.player2.turn_action_history
    saved_rng = gs.rng

    try:
        gs.actions_buffer = []
        gs.last_turn_opponent_actions = []
        gs.auto_events = []
        gs.player1.current_turn_actions = []
        gs.player1.turn_action_history = []
        gs.player2.current_turn_actions = []
        gs.player2.turn_action_history = []
        gs.rng = None
        new_gs = copy.deepcopy(gs)
    finally:
        gs.actions_buffer = saved_actions_buf
        gs.last_turn_opponent_actions = saved_last_opp
        gs.auto_events = saved_auto
        gs.player1.current_turn_actions = saved_p1_cur
        gs.player1.turn_action_history = saved_p1_hist
        gs.player2.current_turn_actions = saved_p2_cur
        gs.player2.turn_action_history = saved_p2_hist
        gs.rng = saved_rng

    new_seed = int(seed) if seed is not None else random.randint(1, 2**31 - 1)
    new_rng = random.Random(new_seed)
    new_gs.rng = new_rng
    new_gs.expose_full_state = False

    cloned = PokemonTCG.__new__(PokemonTCG)
    cloned.seed = new_seed
    cloned.rng = new_rng
    cloned.deck1 = env.deck1
    cloned.deck2 = env.deck2
    cloned.record_game = False
    cloned.expose_full_state = False
    cloned.invalid_action_policy = env.invalid_action_policy
    cloned.state_checker = env.state_checker
    cloned.gamestate = new_gs
    cloned.winner = env.winner
    cloned.recorder = None  # type: ignore
    cloned.start_stage = False
    cloned.cur_available_actions = []
    cloned.reducer = _resume_game_loop(cloned)
    result = cloned.reducer.send(None)
    cloned._remember_available_actions(result)
    return cloned


def _mon_slot_key(mon: Any, gamestate: State | None = None) -> tuple[Any, ...]:
    if mon is None:
        return ("none",)
    name = _norm_name(getattr(mon, "name", ""))
    if gamestate is not None:
        for _pid_tag, pl in (("p1", gamestate.player1), ("p2", gamestate.player2)):
            for i, m in enumerate(pl.active):
                if m is mon:
                    return ("slot", "active", i, name)
            for i, m in enumerate(pl.bench):
                if m is mon:
                    return ("slot", "bench", i, name)
            if mon in pl.hand:
                return ("slot", "hand", 0, name)
            if mon in pl.discard:
                return ("slot", "discard", 0, name)
    pos = str(getattr(getattr(mon, "cardPosition", None), "name", "")).lower()
    idx = max(0, int(getattr(mon, "index", 1) or 1) - 1)
    if pos in ("active", "bench"):
        return ("slot", pos, idx, name)
    return ("slot", pos or "other", 0, name)


def _card_identity_key(card: Any) -> tuple[str, str, str]:
    if card is None:
        return ("", "", "")
    return (
        _norm_name(getattr(card, "name", "")),
        str(getattr(card, "set_name", "")).strip().upper(),
        _norm_num(getattr(card, "number", "")),
    )


def action_signature(action: Any, gamestate: State | None = None) -> tuple[Any, ...]:
    """Object-identity-free canonical signature for matching actions across real/simulated envs."""
    cls_name = type(action).__name__
    pid = getattr(getattr(action, "playerId", None), "name", "")
    src = getattr(action, "source", None)

    if cls_name == "PassTurn":
        return ("PassTurn", pid)

    if cls_name == "AttackAction":
        atk_name = str(getattr(getattr(action, "attack", None), "name", ""))
        tgt_key = _mon_slot_key(getattr(action, "target", None), gamestate)
        return ("AttackAction", pid, _mon_slot_key(src, gamestate), atk_name, tgt_key)

    if cls_name == "UseAbilityAction":
        ab_name = str(getattr(getattr(action, "ability", None), "name", ""))
        return ("UseAbilityAction", pid, _mon_slot_key(src, gamestate), ab_name)

    if cls_name == "RetreatAction":
        retreat_mon = getattr(action, "active_pokemon", None) or src
        return ("RetreatAction", pid, _mon_slot_key(retreat_mon, gamestate))

    if cls_name == "PlayPokemonAction":
        pos_name = getattr(getattr(action, "position", None), "name", "")
        return ("PlayPokemonAction", pid, _card_identity_key(src), pos_name)

    if cls_name in ("EvolvePokemonAction", "AttachEnergyAction", "UseToolAction"):
        tgt_key = _mon_slot_key(getattr(action, "target", None), gamestate)
        return (cls_name, pid, _card_identity_key(src), tgt_key)

    if cls_name in ("UseItemAction", "UseSupporterAction", "PutStadiumAction", "UseStadiumAction", "DiscardStadiumAction"):
        return (cls_name, pid, _card_identity_key(src))

    if cls_name == "ChooseCardAction":
        if getattr(action, "hidden", False):
            return ("ChooseCardAction", pid, "hidden", len(getattr(action, "chosen", []) or []))
        chosen_keys: list[tuple[Any, ...]] = []
        indexed = bool(getattr(action, "indexed", False))
        for item in getattr(action, "chosen", []) or []:
            if hasattr(item, "mode_key"):
                chosen_keys.append(("mode", str(item.mode_key)))
            elif hasattr(item, "damage_counters"):
                chosen_keys.append(("dmg", int(item.damage_counters)))
            elif hasattr(item, "copied_attack"):
                chosen_keys.append(("copy", _norm_name(getattr(item, "name", "")), str(getattr(item.copied_attack, "name", ""))))
            elif indexed and getattr(item, "cardPosition", None) in (CardPosition.ACTIVE, CardPosition.BENCH):
                chosen_keys.append(("board", _mon_slot_key(item, gamestate)))
            else:
                chosen_keys.append(("card", _card_identity_key(item)))
        chosen_keys.sort()
        return ("ChooseCardAction", pid, tuple(chosen_keys))

    return (cls_name, pid, _card_identity_key(src))


def _relaxed_action_sig(sig: tuple[Any, ...]) -> tuple[Any, ...]:
    """Fallback signature stripping set/number and bench indices while keeping semantics intact."""
    cls_name = sig[0]
    if cls_name == "AttackAction":
        return ("AttackAction", sig[1], sig[2][-1], sig[3])
    if cls_name == "UseAbilityAction":
        z = str(sig[2][1]).lower() if len(sig[2]) > 1 else ""
        return ("UseAbilityAction", sig[1], z, sig[2][-1], sig[3])
    if cls_name == "RetreatAction":
        return ("RetreatAction", sig[1], sig[2][-1])
    if cls_name == "PlayPokemonAction":
        return ("PlayPokemonAction", sig[1], sig[2][0], sig[3])
    if cls_name in ("EvolvePokemonAction", "AttachEnergyAction", "UseToolAction"):
        z = str(sig[3][1]).lower() if len(sig[3]) > 1 else ""
        return (cls_name, sig[1], sig[2][0], z, sig[3][-1])
    if cls_name in ("UseItemAction", "UseSupporterAction", "PutStadiumAction", "UseStadiumAction", "DiscardStadiumAction"):
        return (cls_name, sig[1], sig[2][0])
    return sig


def match_action_index(
    sig: tuple[Any, ...],
    avail: Sequence[Any],
    gamestate: State | None = None,
) -> int | None:
    """Match a canonical `action_signature` against `avail` cleanly without index guesswork."""
    if not avail:
        return None
    avail_sigs = [action_signature(act, gamestate) for act in avail]
    for idx, cand_sig in enumerate(avail_sigs):
        if cand_sig == sig:
            return idx

    relaxed_target = _relaxed_action_sig(sig)
    for idx, cand_sig in enumerate(avail_sigs):
        if _relaxed_action_sig(cand_sig) == relaxed_target:
            return idx
    return None


def _mon_obs_digest(mon: dict[str, Any]) -> tuple[Any, ...]:
    return (
        str(mon.get("name", "")),
        str(mon.get("set_name", "")),
        str(mon.get("number", "")),
        int(mon.get("hp", 0)),
        int(mon.get("max_hp", 0)),
        tuple(mon.get("energy") or ()),
        tuple(mon.get("tool") or ()),
        tuple(mon.get("evolved") or ()),
        tuple(mon.get("conditions") or ()),
        bool(mon.get("abilityUsed", False)),
        bool(mon.get("firstTurnPlayed", False)),
        mon.get("_retreat_locked_turn"),
        mon.get("_all_attacks_locked_turn"),
        mon.get("_locked_attack_name"),
        mon.get("_protect_turn"),
        int(mon.get("_solar_transfer_uses", 0) or 0),
        mon.get("dig_protected_turn"),
    )


def _flags_digest(flags: dict[str, Any]) -> tuple[Any, ...]:
    items = []
    for k, v in sorted(flags.items()):
        if isinstance(v, dict):
            items.append((k, tuple(sorted((str(sk), bool(sv)) for sk, sv in v.items()))))
        else:
            items.append((k, v))
    return tuple(items)


def board_and_flags_signature(obs: dict[str, Any]) -> tuple[Any, ...]:
    """Full immutable board + hand + flags digest to invalidate cached plans on any mutation."""
    self_obs = obs.get("self") or {}
    opp_obs = obs.get("opponent") or {}

    def _card_counter(cards: list[dict[str, Any]] | None) -> tuple[tuple[str, str, str, int], ...]:
        ctr = Counter(_card_key(c) for c in (cards or []))
        return tuple(sorted((n, s, num, cnt) for (n, s, num), cnt in ctr.items()))

    return (
        int(obs.get("turn_number", 0)),
        str(obs.get("turn", "")),
        bool(obs.get("is_choosing_card", False)),
        tuple((str(s.get("name", "")), str(s.get("played_from", ""))) for s in (obs.get("stadium_detail") or obs.get("stadium") or [])),
        _card_counter(self_obs.get("hand")),
        int(self_obs.get("deck_count", 0)),
        int(self_obs.get("prize_count", 0)),
        _card_counter(self_obs.get("discard")),
        tuple(_mon_obs_digest(m) for m in (self_obs.get("active") or [])),
        tuple(_mon_obs_digest(m) for m in (self_obs.get("bench") or [])),
        _flags_digest(self_obs.get("public_flags") or {}),
        int(opp_obs.get("hand_count", 0)),
        int(opp_obs.get("deck_count", 0)),
        int(opp_obs.get("prize_count", 0)),
        _card_counter(opp_obs.get("discard")),
        tuple(_mon_obs_digest(m) for m in (opp_obs.get("active") or [])),
        tuple(_mon_obs_digest(m) for m in (opp_obs.get("bench") or [])),
        _flags_digest(opp_obs.get("public_flags") or {}),
    )
