from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
ENGINE_SRC = ROOT / "external" / "ptcg-engine" / "src"
if str(ENGINE_SRC) not in sys.path:
    sys.path.insert(0, str(ENGINE_SRC))

import ptcg.core.ability_handler as ptcg_ability_handler
import ptcg.core.reducer as ptcg_reducer
import ptcg.utils.utils as ptcg_utils
from ptcg.core.action import AttackAction
from ptcg.core.card import Card, PokemonCard
from ptcg.core.card_registry import CardList, _CardMeta, _normalize_name, registry
from ptcg.core.enums import CardPosition, CardType, PokemonPosition, Stage
from ptcg.core.envs import PokemonTCG
from ptcg.core.player import Player

_REGISTERED = False
_HOOKS_INSTALLED = False


def _trigger_bench_entry_stadiums(card: object, state) -> None:
    if not getattr(state, "stadium", None):
        return
    if not isinstance(card, PokemonCard):
        return
    for stadium in list(state.stadium):
        hook = getattr(stadium, "on_pokemon_benched", None)
        if callable(hook):
            hook(card, state)


def _clear_active_only_effects(pokemon: object) -> None:
    if hasattr(pokemon, "_locked_attack_name"):
        pokemon._locked_attack_name = None
    if hasattr(pokemon, "_locked_attack_turn"):
        pokemon._locked_attack_turn = None
    if hasattr(pokemon, "_all_attacks_locked_turn"):
        pokemon._all_attacks_locked_turn = None
    if hasattr(pokemon, "_retreat_locked_turn"):
        pokemon._retreat_locked_turn = None
    if hasattr(pokemon, "_is_poisoned"):
        pokemon._is_poisoned = False
    if hasattr(pokemon, "specialCondition"):
        pokemon.specialCondition = None
    if hasattr(pokemon, "specialConditions") and isinstance(pokemon.specialConditions, set):
        pokemon.specialConditions.clear()


def _install_engine_hooks() -> None:
    """Install clone-safe runtime hooks for Stage 2 mechanics without editing external/ptcg-engine."""
    global _HOOKS_INSTALLED
    if _HOOKS_INSTALLED:
        return

    from src.cards.engine_cards.stage2_batch3 import (
        apply_gravity_mountain_to_pokemon,
        pokemon_max_hp,
    )

    orig_pokemon_init = PokemonCard.__init__

    def wrapped_pokemon_init(self) -> None:
        orig_pokemon_init(self)
        if not hasattr(self, "specialConditions") or self.specialConditions is None:
            self.specialConditions = set()

    PokemonCard.__init__ = wrapped_pokemon_init

    orig_play_pokemon = ptcg_reducer.reduce_play_pokemon_action
    orig_evolve_pokemon = ptcg_reducer.reduce_evolve_pokemon_action
    orig_move_cards = ptcg_utils.move_cards
    orig_retreat_cost = ptcg_utils.get_effective_retreat_cost
    orig_trigger_attack = ptcg_ability_handler.trigger_attack_abilities
    orig_next_turn = ptcg_utils.next_turn
    orig_switch_pokemon = ptcg_utils.switch_pokemon
    orig_move_pokemon = ptcg_utils.move_pokemon
    orig_player_get_actions = Player.get_actions
    orig_determine_first = PokemonTCG._determine_first_player

    def wrapped_play_pokemon(action, state):
        orig_play_pokemon(action, state)
        if action.position == PokemonPosition.BENCH:
            _trigger_bench_entry_stadiums(action.source, state)

    def wrapped_evolve_pokemon(action, state):
        evolving = action.target
        evolved = action.source
        damage_taken = max(0, pokemon_max_hp(evolving) - evolving.hp)
        orig_evolve_pokemon(action, state)
        _clear_active_only_effects(evolved)
        att_hp_bonus = 0
        for att in getattr(evolved, "attachment", []):
            att_hp_bonus += int(getattr(att, "hp_bonus", 0))
            if getattr(evolved, "cardType", None) == CardType.GRASS:
                att_hp_bonus += int(getattr(att, "grass_hp_bonus", 0))
            if str(getattr(evolved, "name", "")).startswith("Cynthia's "):
                att_hp_bonus += int(getattr(att, "cynthia_hp_bonus", 0))
        evolved.max_hp = int(type(evolved)().hp) + att_hp_bonus
        evolved.hp = max(0, evolved.max_hp - damage_taken)
        if any(getattr(s, "reduces_stage2_hp", 0) > 0 for s in getattr(state, "stadium", [])):
            apply_gravity_mountain_to_pokemon(evolved)

    def wrapped_move_cards(cards, source_pos, target_pos, state):
        orig_move_cards(cards, source_pos, target_pos, state)
        if target_pos[1] == CardPosition.BENCH and source_pos[1] in (
            CardPosition.HAND,
            CardPosition.LEFT,
            CardPosition.DISCARD,
        ):
            moved = cards if isinstance(cards, (list, tuple)) else [cards]
            for card in moved:
                _trigger_bench_entry_stadiums(card, state)

    def wrapped_retreat_cost(pokemon, state):
        if str(getattr(pokemon, "name", "")).startswith("N's ") and any(
            getattr(s, "ns_free_retreat", False) for s in getattr(state, "stadium", [])
        ):
            return []
        cost = list(orig_retreat_cost(pokemon, state))
        if not cost or ptcg_utils.is_tools_suppressed(state):
            return cost
        reduction = 0
        for att in getattr(pokemon, "attachment", []):
            reduction += int(getattr(att, "retreat_reduction", 0))
        if reduction <= 0:
            return cost
        return cost[reduction:] if reduction < len(cost) else []

    def wrapped_trigger_attack(action, state):
        orig_trigger_attack(action, state)
        if (
            isinstance(action, AttackAction)
            and getattr(action.source, "cardType", None) == CardType.FIGHTING
            and action.target in ptcg_utils.opponent_active(state)
            and action.attack.damage > 0
        ):
            bonus = int(getattr(ptcg_utils.current_player(state), "fighting_damage_bonus", 0))
            if bonus > 0:
                action.attack.damage += bonus
        if (
            isinstance(action, AttackAction)
            and action.target in ptcg_utils.opponent_active(state)
            and action.attack.damage > 0
        ):
            from ptcg.core.enums import PokemonType, SpecialCondition

            cur_p = ptcg_utils.current_player(state)
            ex_bonus = int(getattr(cur_p, "ex_damage_bonus", 0))
            if ex_bonus > 0 and getattr(action.target, "pokemonType", None) == PokemonType.EX:
                action.attack.damage += ex_bonus

            is_poisoned = bool(
                getattr(action.source, "_is_poisoned", False)
                or SpecialCondition.POISONED in getattr(action.source, "specialConditions", set())
            )
            if is_poisoned and not ptcg_utils.is_tools_suppressed(state):
                for att in getattr(action.source, "attachment", []):
                    p_bonus = int(getattr(att, "poison_damage_bonus", 0))
                    if p_bonus > 0:
                        action.attack.damage += p_bonus

    def wrapped_next_turn(state):
        player = ptcg_utils.current_player(state)
        player.fighting_damage_bonus = 0
        player.ex_damage_bonus = 0
        orig_next_turn(state)

    def wrapped_switch_pokemon(pokemon1, pokemon2, player):
        orig_switch_pokemon(pokemon1, pokemon2, player)
        if pokemon1.position == PokemonPosition.BENCH:
            _clear_active_only_effects(pokemon1)
        if pokemon2.position == PokemonPosition.BENCH:
            _clear_active_only_effects(pokemon2)

    def wrapped_move_pokemon(player, pokemon):
        orig_move_pokemon(player, pokemon)
        mon = pokemon[0] if isinstance(pokemon, list) else pokemon
        if getattr(mon, "position", None) == PokemonPosition.BENCH:
            _clear_active_only_effects(mon)

    ptcg_reducer.reduce_play_pokemon_action = wrapped_play_pokemon
    ptcg_reducer.reduce_evolve_pokemon_action = wrapped_evolve_pokemon
    ptcg_utils.move_cards = wrapped_move_cards
    ptcg_utils.get_effective_retreat_cost = wrapped_retreat_cost
    ptcg_ability_handler.trigger_attack_abilities = wrapped_trigger_attack
    ptcg_utils.next_turn = wrapped_next_turn
    def wrapped_player_get_actions(self, state):
        actions = orig_player_get_actions(self, state)
        if self.firstTurn and getattr(state, "turn_number", 0) >= 1:
            # Official PTCG rules: going-second player CAN play a Supporter and attack on their first turn
            # (normal evolution stays blocked by self.firstTurn and pokemon.firstTurnPlayed).
            from ptcg.core.card import SupporterCard

            def _t1_key(a):
                return (
                    type(a),
                    id(getattr(a, "source", None)),
                    getattr(getattr(a, "attack", None), "name", None),
                    id(getattr(a, "target", None)),
                )

            existing_keys = {_t1_key(a) for a in actions}
            extra_t1 = []
            if not self.supporterPlayedTurn:
                for card in self.hand:
                    if isinstance(card, SupporterCard):
                        for act in card.get_actions(state):
                            k = _t1_key(act)
                            if k not in existing_keys:
                                extra_t1.append(act)
                                existing_keys.add(k)
            for card in self.active:
                for act in card.get_actions(state):
                    if isinstance(act, AttackAction):
                        k = _t1_key(act)
                        if k not in existing_keys:
                            extra_t1.append(act)
                            existing_keys.add(k)
            if extra_t1:
                if actions and type(actions[-1]).__name__ == "PassTurn":
                    actions = actions[:-1] + extra_t1 + [actions[-1]]
                else:
                    actions = actions + extra_t1
        elif self.firstTurn and getattr(state, "turn_number", 0) == 0:
            # Going-first player cannot attack on Turn 0 (including Tool attacks).
            actions = [a for a in actions if not isinstance(a, AttackAction)]
        return actions

    def wrapped_determine_first(self):
        chosen_first = getattr(self.gamestate, "_chosen_first_player_id", None)
        if chosen_first is not None:
            self.gamestate.turn = chosen_first
            first_player = ptcg_utils.current_player(self.gamestate)
            second_player = ptcg_utils.opponent_player(self.gamestate)
            first_player.supporterPlayedTurn = True
            second_player.supporterPlayedTurn = False
        else:
            orig_determine_first(self)
            first_player = ptcg_utils.current_player(self.gamestate)
            second_player = ptcg_utils.opponent_player(self.gamestate)
            second_player.supporterPlayedTurn = False
        if first_player.left:
            ptcg_utils.move_cards(
                first_player.left[0],
                (first_player.id, CardPosition.LEFT),
                (first_player.id, CardPosition.HAND),
                self.gamestate,
            )
            self.gamestate.auto_events.append(
                f"{first_player.id.name} goes first and drew 1 card for Turn 1."
            )

    ptcg_utils.switch_pokemon = wrapped_switch_pokemon
    ptcg_utils.move_pokemon = wrapped_move_pokemon
    Player.get_actions = wrapped_player_get_actions
    PokemonTCG._determine_first_player = wrapped_determine_first

    replacements = [
        ("reduce_play_pokemon_action", orig_play_pokemon, wrapped_play_pokemon),
        ("reduce_evolve_pokemon_action", orig_evolve_pokemon, wrapped_evolve_pokemon),
        ("move_cards", orig_move_cards, wrapped_move_cards),
        ("get_effective_retreat_cost", orig_retreat_cost, wrapped_retreat_cost),
        ("trigger_attack_abilities", orig_trigger_attack, wrapped_trigger_attack),
        ("next_turn", orig_next_turn, wrapped_next_turn),
        ("switch_pokemon", orig_switch_pokemon, wrapped_switch_pokemon),
        ("move_pokemon", orig_move_pokemon, wrapped_move_pokemon),
    ]
    for mod_name, mod in list(sys.modules.items()):
        if mod is None:
            continue
        if not (mod_name.startswith("ptcg.") or mod_name.startswith("src.cards.engine_cards.")):
            continue
        for attr, orig_fn, wrapped_fn in replacements:
            if getattr(mod, attr, None) is orig_fn:
                setattr(mod, attr, wrapped_fn)

    # Stage 4 Batch 2 hooks: Area Zero 8-bench, Fairy Zone, Lillie's Pearl, Powerglass, Stadium/Hand abilities
    from ptcg.utils.checker import StateChecker
    from src.cards.engine_cards.stage4_batch2 import (
        enforce_bench_limit_for_player,
        sync_area_zero_bench_sizes,
        trigger_powerglass_if_equipped,
    )

    orig_check_zone_sizes = StateChecker._check_zone_sizes
    orig_reduce_attack_action = ptcg_reducer.reduce_attack_action
    orig_handle_knockout = ptcg_reducer._handle_knockout

    def wrapped_check_zone_sizes(self, state, player):
        sync_area_zero_bench_sizes(state)
        for zone_config in self.POKEMON_ZONES + self.CARD_ZONES:
            zone = getattr(player, zone_config.attr_name)
            size = len(zone)
            max_sz = (
                int(getattr(player, "benchSize", 5))
                if zone_config.attr_name == "bench"
                else zone_config.max_size
            )
            if zone_config.exact_size is not None and size != zone_config.exact_size:
                self._add_error(
                    state,
                    f"[{player.id}] {zone_config.attr_name} size={size}, expected exact={zone_config.exact_size}",
                )
            elif max_sz is not None and size > max_sz:
                self._add_error(
                    state,
                    f"[{player.id}] {zone_config.attr_name} size={size}, max allowed={max_sz}",
                )

    def wrapped_reduce_attack_action(action, state, *args, **kwargs):
        player = ptcg_utils.current_player(state)
        opponent = ptcg_utils.opponent_player(state)
        target = getattr(action, "target", None)
        attacker = getattr(action, "source", None)
        auto_end = kwargs.get("auto_end_turn", True)

        # Fairy Zone (Lillie's Clefairy ex): opponent's Dragon Pokemon gain Psychic weakness
        orig_weakness = None
        fairy_zone_on = any(
            getattr(m, "enables_fairy_zone", False)
            for m in list(player.active) + list(player.bench)
        )
        if fairy_zone_on and target is not None and getattr(target, "cardType", None) == CardType.DRAGON:
            orig_weakness = list(target.weakness)
            target.weakness = [CardType.PSYCHIC]

        # Lillie's Pearl: 1 fewer prize on KO by opponent attack damage
        orig_prize = None
        if (
            target is not None
            and str(getattr(target, "name", "")).startswith("Lillie's ")
            and not ptcg_utils.is_tools_suppressed(state)
            and any(getattr(att, "reduces_lillies_prizes", 0) > 0 for att in getattr(target, "attachment", []))
        ):
            orig_prize = int(target.prize)
            target.prize = max(0, orig_prize - 1)

        try:
            if auto_end and attacker is not None and any(
                getattr(att, "recharges_basic_energy", False) for att in getattr(attacker, "attachment", [])
            ):
                new_kw = dict(kwargs)
                new_kw["auto_end_turn"] = False
                yield from orig_reduce_attack_action(action, state, *args, **new_kw)
                yield from trigger_powerglass_if_equipped(attacker, player, state)
                ptcg_utils.next_turn(state)
            else:
                yield from orig_reduce_attack_action(action, state, *args, **kwargs)
        finally:
            if orig_weakness is not None and target is not None:
                target.weakness = orig_weakness
            if orig_prize is not None and target is not None:
                target.prize = orig_prize

    def wrapped_handle_knockout(target, attacker, opponent, state):
        yield from orig_handle_knockout(target, attacker, opponent, state)
        sync_area_zero_bench_sizes(state)
        if len(opponent.bench) > int(getattr(opponent, "benchSize", 5)):
            yield from enforce_bench_limit_for_player(opponent, state)

    prev_play_mon = ptcg_reducer.reduce_play_pokemon_action

    def wrapped_play_mon_az(action, state):
        prev_play_mon(action, state)
        sync_area_zero_bench_sizes(state)

    prev_player_get_actions = Player.get_actions

    def wrapped_player_get_actions_b2(self, state):
        sync_area_zero_bench_sizes(state)
        actions = prev_player_get_actions(self, state)
        extra = []
        # Stadium in-play abilities (e.g., Academy at Night)
        for stad in getattr(state, "stadium", []):
            fn = getattr(stad, "get_in_play_actions", None)
            if callable(fn):
                extra.extend(fn(state))
        # Hand-triggered Pokemon abilities (e.g., Talonflame ex Excited Dive)
        for card in list(self.hand):
            fn = getattr(card, "get_hand_ability_actions", None)
            if callable(fn):
                extra.extend(fn(state))
        if extra:
            if actions and type(actions[-1]).__name__ == "PassTurn":
                actions = actions[:-1] + extra + [actions[-1]]
            else:
                actions = actions + extra
        return actions

    StateChecker._check_zone_sizes = wrapped_check_zone_sizes
    ptcg_reducer.reduce_attack_action = wrapped_reduce_attack_action
    ptcg_reducer._handle_knockout = wrapped_handle_knockout
    ptcg_reducer.reduce_play_pokemon_action = wrapped_play_mon_az
    Player.get_actions = wrapped_player_get_actions_b2

    for mod_name, mod in list(sys.modules.items()):
        if mod is None:
            continue
        if not (mod_name.startswith("ptcg.") or mod_name.startswith("src.cards.engine_cards.")):
            continue
        if getattr(mod, "reduce_attack_action", None) is orig_reduce_attack_action:
            setattr(mod, "reduce_attack_action", wrapped_reduce_attack_action)
        if getattr(mod, "_handle_knockout", None) is orig_handle_knockout:
            setattr(mod, "_handle_knockout", wrapped_handle_knockout)
        if getattr(mod, "reduce_play_pokemon_action", None) is prev_play_mon:
            setattr(mod, "reduce_play_pokemon_action", wrapped_play_mon_az)

    # Stage 4 Batch 3 hooks: Meganium Wild Growth, Crustle immunity, Spiky Energy, Briar, Protect Charge, Watchtower, Forest of Vitality
    from ptcg.core.action import EvolvePokemonAction, UseAbilityAction
    from ptcg.core.enums import PokemonRule, PokemonType
    from src.cards.engine_cards.stage4_batch3 import (
        has_forest_of_vitality,
        has_watchtower_in_play,
        sync_festival_grounds_status,
        sync_meganium_wild_growth,
    )

    prev_check_zones_b3 = StateChecker._check_zone_sizes
    prev_reduce_atk_b3 = ptcg_reducer.reduce_attack_action
    prev_player_actions_b3 = Player.get_actions

    def wrapped_check_zones_b3(self, state, player):
        sync_meganium_wild_growth(state)
        sync_festival_grounds_status(state)
        return prev_check_zones_b3(self, state, player)

    def wrapped_reduce_attack_b3(action, state, *args, **kwargs):
        player = ptcg_utils.current_player(state)
        opponent = ptcg_utils.opponent_player(state)
        attacker = getattr(action, "source", None)
        target = getattr(action, "target", None)
        atk_name = getattr(getattr(action, "attack", None), "name", "")
        ignores_effects = atk_name in ("Superb Scissors", "Shred")

        # Crustle Mysterious Rock Inn: prevent all damage from opponent's Pokemon ex
        if (
            not ignores_effects
            and target is not None
            and getattr(target, "immune_to_ex_damage", False)
            and not any(getattr(s, "suppresses_evolution_abilities", False) for s in getattr(state, "stadium", []))
            and getattr(attacker, "pokemonType", None) == PokemonType.EX
        ):
            action.attack.damage = 0

        # Genesect ex Protect Charge: -30 damage during opponent's next turn
        if (
            not ignores_effects
            and target is not None
            and getattr(target, "_protect_turn", None) == state.turn_number
            and action.attack.damage > 0
        ):
            action.attack.damage = max(0, int(action.attack.damage) - int(getattr(target, "_protect_amount", 30)))

        # Snapshot Active target for Spiky Energy (triggers even if target is KO'd!)
        target_was_active = target is not None and target in opponent.active
        target_hp_before = int(getattr(target, "hp", 0)) if target_was_active else 0
        spiky_counters = (
            sum(int(getattr(att, "spiky_damage_counters", 0)) for att in getattr(target, "attachment", []))
            if target_was_active
            else 0
        )

        # Briar: +1 Prize if Active KO'd by damage from your Tera Pokemon's attack
        briar_bump = (
            getattr(player, "briar_active_turn", None) == state.turn_number
            and target_was_active
            and getattr(attacker, "pokemonRule", None) == PokemonRule.TERA
            and int(getattr(action.attack, "damage", 0)) > 0
        )
        orig_prize_b3 = None
        if briar_bump and target is not None:
            orig_prize_b3 = int(target.prize)
            target.prize = orig_prize_b3 + 1

        try:
            yield from prev_reduce_atk_b3(action, state, *args, **kwargs)
        finally:
            if orig_prize_b3 is not None and target is not None:
                target.prize = orig_prize_b3

        # Trigger Spiky Energy recoil on attacker if target took attack damage
        if target_was_active and spiky_counters > 0 and attacker is not None:
            took_dmg = (target not in opponent.active) or (int(getattr(target, "hp", 0)) < target_hp_before)
            if took_dmg and attacker in player.active:
                attacker.hp = int(attacker.hp) - (10 * spiky_counters)
                if attacker.hp <= 0:
                    saved_turn = state.turn
                    state.turn = opponent.id
                    try:
                        yield from ptcg_reducer._handle_knockout(attacker, opponent, player, state)
                    finally:
                        state.turn = saved_turn

        sync_meganium_wild_growth(state)
        sync_festival_grounds_status(state)

    def wrapped_player_actions_b3(self, state):
        sync_meganium_wild_growth(state)
        sync_festival_grounds_status(state)
        actions = prev_player_actions_b3(self, state)

        # Unified ability suppression: Watchtower (Colorless), Legendary Pyroduct (Evolutions), Iron Thorns ex (Rule Box), Patrat (Adrena-Brain)
        from src.cards.engine_cards.stage4_batch4 import (
            is_patrat_watchful_eye_active,
            is_pokemon_ability_suppressed,
        )

        patrat_on = is_patrat_watchful_eye_active(state)
        filtered_actions = []
        for a in actions:
            if isinstance(a, UseAbilityAction) and isinstance(getattr(a, "source", None), PokemonCard):
                if is_pokemon_ability_suppressed(a.source, state):
                    continue
                if patrat_on and getattr(getattr(a, "ability", None), "name", "") == "Adrena-Brain":
                    continue
            filtered_actions.append(a)
        actions = filtered_actions

        # Forest of Vitality: allow Grass Pokemon to evolve into Grass Pokemon on same turn played (except first turn)
        if has_forest_of_vitality(state) and not self.firstTurn:
            existing_evos = {
                (getattr(a, "source", None), getattr(a, "target", None))
                for a in actions
                if isinstance(a, EvolvePokemonAction)
            }
            extra_evos = []
            for hand_card in self.hand:
                if (
                    isinstance(hand_card, PokemonCard)
                    and hand_card.stage in (Stage.STAGE_1, Stage.STAGE_2)
                    and hand_card.cardType == CardType.GRASS
                ):
                    for board_mon in list(self.active) + list(self.bench):
                        if (
                            board_mon.cardType == CardType.GRASS
                            and board_mon.name in getattr(hand_card, "evolveFrom", [])
                            and (hand_card, board_mon) not in existing_evos
                        ):
                            extra_evos.append(EvolvePokemonAction(state.turn, hand_card, board_mon))
                            existing_evos.add((hand_card, board_mon))
            if extra_evos:
                if actions and type(actions[-1]).__name__ == "PassTurn":
                    actions = actions[:-1] + extra_evos + [actions[-1]]
                else:
                    actions = actions + extra_evos

        return actions

    StateChecker._check_zone_sizes = wrapped_check_zones_b3
    ptcg_reducer.reduce_attack_action = wrapped_reduce_attack_b3
    Player.get_actions = wrapped_player_actions_b3

    for mod_name, mod in list(sys.modules.items()):
        if mod is None:
            continue
        if not (mod_name.startswith("ptcg.") or mod_name.startswith("src.cards.engine_cards.")):
            continue
        if getattr(mod, "reduce_attack_action", None) is prev_reduce_atk_b3:
            setattr(mod, "reduce_attack_action", wrapped_reduce_attack_b3)

    # Stage 4 Batch 5 hooks: Ignition Energy, Battle Cage / Hide 'n' Sneak / Mist Energy, Legacy Energy, ACE Nullifier, Counter Gain / Nighttime Mine
    from src.cards.engine_cards.stage4_batch5 import (
        apply_colorless_delta,
        discard_ignition_energy_for_player,
        get_net_colorless_cost_delta,
        has_active_ace_nullifier,
        is_ace_spec_card,
        is_damage_counters_blocked,
        sync_ignition_energy,
    )

    prev_check_zones_b5 = StateChecker._check_zone_sizes
    prev_reduce_atk_b5 = ptcg_reducer.reduce_attack_action
    prev_reduce_eff_b5 = ptcg_reducer.reduce_effect_action
    prev_next_turn_b5 = ptcg_utils.next_turn
    prev_player_actions_b5 = Player.get_actions
    prev_evolve_b5 = ptcg_reducer.reduce_evolve_pokemon_action

    def wrapped_check_zones_b5(self, state, player):
        sync_ignition_energy(state)
        return prev_check_zones_b5(self, state, player)

    def wrapped_evolve_b5(action, state):
        prev_evolve_b5(action, state)
        sync_ignition_energy(state)

    def wrapped_next_turn_b5(state):
        player = ptcg_utils.current_player(state)
        discard_ignition_energy_for_player(player, state)
        prev_next_turn_b5(state)

    def wrapped_reduce_eff_b5(action, state):
        target = getattr(action, "target", None)
        if target is not None and isinstance(target, PokemonCard):
            src = getattr(action, "source", None)
            from_ab = isinstance(src, PokemonCard) and getattr(src, "name", "") in (
                "Munkidori",
                "Dusclops",
                "Dusknoir",
            )
            if is_damage_counters_blocked(target, state, from_ability=from_ab):
                if getattr(action, "effect", None) is not None:
                    action.effect.dc = 0
                    action.effect.specialCondition = None
                return
        yield from prev_reduce_eff_b5(action, state)

    def wrapped_reduce_atk_b5(action, state, *args, **kwargs):
        player = ptcg_utils.current_player(state)
        opp = ptcg_utils.opponent_player(state)
        target = getattr(action, "target", None)
        atk_name = getattr(getattr(action, "attack", None), "name", "")
        if atk_name == "Destructive Drill" and target is not None:
            # Destructive Drill ignores effects on opponent's Active Pokemon (e.g. Crustle immunity)
            orig_imm = getattr(target, "immune_to_ex_damage", False)
            target.immune_to_ex_damage = False
        else:
            orig_imm = None

        # Legacy Energy: -1 Prize once per game if KO'd by opponent's attack damage
        legacy_applied = False
        orig_prize_b5 = None
        target_was_active = target is not None and target in opp.active
        if (
            target_was_active
            and not getattr(opp, "legacy_energy_used", False)
            and int(getattr(getattr(action, "attack", None), "damage", 0)) > 0
            and any(getattr(att, "reduces_legacy_prizes", 0) > 0 for att in getattr(target, "attachment", []))
        ):
            orig_prize_b5 = int(target.prize)
            target.prize = max(0, orig_prize_b5 - 1)
            legacy_applied = True

        try:
            yield from prev_reduce_atk_b5(action, state, *args, **kwargs)
        finally:
            if orig_imm is not None and target is not None:
                target.immune_to_ex_damage = orig_imm
            if orig_prize_b5 is not None and target is not None:
                target.prize = orig_prize_b5
                if legacy_applied and target not in opp.active and target not in opp.bench:
                    opp.legacy_energy_used = True

    def wrapped_player_actions_b5(self, state):
        sync_ignition_energy(state)
        actions = prev_player_actions_b5(self, state)
        opp = state.player2 if self is state.player1 else state.player1

        # Genesect (SFA 40) ACE Nullifier: block opponent ACE SPEC cards played from hand
        if has_active_ace_nullifier(opp, state):
            actions = [
                a
                for a in actions
                if not (
                    type(a).__name__ in ("UseItemAction", "UseToolAction", "PutStadiumAction", "AttachEnergyAction")
                    and is_ace_spec_card(getattr(a, "source", None))
                )
            ]

        # Counter Gain (-1 {C} when behind on prizes) & Nighttime Mine (+1 {C} on Tera Pokemon)
        if self.active:
            act_mon = self.active[0]
            delta = get_net_colorless_cost_delta(act_mon, self, opp, state)
            if delta > 0:
                kept = []
                for a in actions:
                    if isinstance(a, AttackAction) and a.source is act_mon:
                        base_c = (
                            act_mon._effective_blood_moon_cost(state)
                            if a.attack.name == "Blood Moon" and hasattr(act_mon, "_effective_blood_moon_cost")
                            else list(a.attack.cost)
                        )
                        eff_c = apply_colorless_delta(base_c, delta)
                        if not ptcg_utils.check_energy(eff_c, list(act_mon.energy)):
                            continue
                    kept.append(a)
                actions = kept
            elif delta < 0 and opp.active:
                locked_turn = getattr(act_mon, "_all_attacks_locked_turn", None)
                locked_name = getattr(act_mon, "_locked_attack_name", None)
                locked_name_turn = getattr(act_mon, "_locked_attack_turn", None)
                if locked_turn != state.turn_number:
                    existing_atk_names = {
                        a.attack.name for a in actions if isinstance(a, AttackAction) and a.source is act_mon
                    }
                    extra = []
                    for atk in getattr(act_mon, "attacks", []):
                        if atk.name in existing_atk_names:
                            continue
                        if locked_name == atk.name and locked_name_turn == state.turn_number:
                            continue
                        base_c = (
                            act_mon._effective_blood_moon_cost(state)
                            if atk.name == "Blood Moon" and hasattr(act_mon, "_effective_blood_moon_cost")
                            else list(atk.cost)
                        )
                        eff_c = apply_colorless_delta(base_c, delta)
                        if ptcg_utils.check_energy(eff_c, list(act_mon.energy)):
                            for tgt in opp.active:
                                extra.append(AttackAction(state.turn, act_mon, atk, tgt))
                    if extra:
                        if actions and type(actions[-1]).__name__ == "PassTurn":
                            actions = actions[:-1] + extra + [actions[-1]]
                        else:
                            actions = actions + extra

        return actions

    StateChecker._check_zone_sizes = wrapped_check_zones_b5
    ptcg_reducer.reduce_evolve_pokemon_action = wrapped_evolve_b5
    ptcg_utils.next_turn = wrapped_next_turn_b5
    ptcg_reducer.reduce_effect_action = wrapped_reduce_eff_b5
    ptcg_reducer.reduce_attack_action = wrapped_reduce_atk_b5
    Player.get_actions = wrapped_player_actions_b5

    for mod_name, mod in list(sys.modules.items()):
        if mod is None:
            continue
        if not (mod_name.startswith("ptcg.") or mod_name.startswith("src.cards.engine_cards.")):
            continue
        if getattr(mod, "reduce_attack_action", None) is prev_reduce_atk_b5:
            setattr(mod, "reduce_attack_action", wrapped_reduce_atk_b5)
        if getattr(mod, "reduce_effect_action", None) is prev_reduce_eff_b5:
            setattr(mod, "reduce_effect_action", wrapped_reduce_eff_b5)
        if getattr(mod, "next_turn", None) is prev_next_turn_b5:
            setattr(mod, "next_turn", wrapped_next_turn_b5)
        if getattr(mod, "reduce_evolve_pokemon_action", None) is prev_evolve_b5:
            setattr(mod, "reduce_evolve_pokemon_action", wrapped_evolve_b5)

    # Stage 4 Batch 6 hooks: Brave Bangle, Gladion's Final Battle, Team Rocket KO/Supporter tracking, universal Torment lock
    from ptcg.core.action import UseSupporterAction
    from src.cards.engine_cards.stage4_batch4 import has_rule_box
    from src.cards.engine_cards.stage4_batch6 import is_team_rockets_pokemon, is_team_rockets_supporter

    prev_trigger_atk_b6 = ptcg_ability_handler.trigger_attack_abilities
    prev_next_turn_b6 = ptcg_utils.next_turn
    prev_ko_b6 = ptcg_reducer._handle_knockout
    prev_player_actions_b6 = Player.get_actions
    prev_record_action_b6 = Player.record_action

    def wrapped_trigger_atk_b6(action, state):
        prev_trigger_atk_b6(action, state)
        if (
            isinstance(action, AttackAction)
            and action.target in ptcg_utils.opponent_active(state)
            and action.attack.damage > 0
            and not has_rule_box(action.source)
        ):
            cur_p = ptcg_utils.current_player(state)
            nrb_bonus = int(getattr(cur_p, "non_rulebox_damage_bonus", 0))
            if nrb_bonus > 0:
                action.attack.damage += nrb_bonus
            if (
                getattr(action.target, "pokemonType", None) == PokemonType.EX
                and not ptcg_utils.is_tools_suppressed(state)
            ):
                for att in getattr(action.source, "attachment", []):
                    bb = int(getattr(att, "brave_bangle_bonus", 0))
                    if bb > 0:
                        action.attack.damage += bb

    def wrapped_next_turn_b6(state):
        player = ptcg_utils.current_player(state)
        player.non_rulebox_damage_bonus = 0
        player.team_rocket_ko_last_turn = False
        player.team_rocket_supporter_played = False
        player._proton_used_t0 = False
        prev_next_turn_b6(state)

    def wrapped_ko_b6(target, attacker, opponent, state):
        if is_team_rockets_pokemon(target):
            opponent.team_rocket_ko_last_turn = True
        yield from prev_ko_b6(target, attacker, opponent, state)

    def wrapped_record_action_b6(self, action):
        if isinstance(action, UseSupporterAction) and is_team_rockets_supporter(getattr(action, "source", None)):
            self.team_rocket_supporter_played = True
        return prev_record_action_b6(self, action)

    def wrapped_player_actions_b6(self, state):
        actions = prev_player_actions_b6(self, state)
        # Allow Turn-0 going-first Supporters (e.g., Team Rocket's Proton DRI-177) even when supporterPlayedTurn is True
        if self.firstTurn and getattr(state, "turn_number", 0) == 0 and self.supporterPlayedTurn:
            existing_sources = {getattr(a, "source", None) for a in actions if isinstance(a, UseSupporterAction)}
            extra_supps = []
            for card in self.hand:
                if getattr(card, "id", "") == "DRI-177" and card not in existing_sources:
                    extra_supps.extend(card.get_actions(state))
            if extra_supps:
                if actions and type(actions[-1]).__name__ == "PassTurn":
                    actions = actions[:-1] + extra_supps + [actions[-1]]
                else:
                    actions = actions + extra_supps
        # Enforce universal attack-name lock (e.g. Murkrow's Torment on any Pokemon)
        if self.active:
            act_mon = self.active[0]
            lock_name = getattr(act_mon, "_locked_attack_name", None)
            lock_turn = getattr(act_mon, "_locked_attack_turn", None)
            if lock_name and lock_turn == state.turn_number:
                actions = [
                    a
                    for a in actions
                    if not (isinstance(a, AttackAction) and a.source is act_mon and a.attack.name == lock_name)
                ]
        return actions

    ptcg_ability_handler.trigger_attack_abilities = wrapped_trigger_atk_b6
    ptcg_utils.next_turn = wrapped_next_turn_b6
    ptcg_reducer._handle_knockout = wrapped_ko_b6
    Player.record_action = wrapped_record_action_b6
    Player.get_actions = wrapped_player_actions_b6

    for mod_name, mod in list(sys.modules.items()):
        if mod is None:
            continue
        if not (mod_name.startswith("ptcg.") or mod_name.startswith("src.cards.engine_cards.")):
            continue
        if getattr(mod, "trigger_attack_abilities", None) is prev_trigger_atk_b6:
            setattr(mod, "trigger_attack_abilities", wrapped_trigger_atk_b6)
        if getattr(mod, "next_turn", None) is prev_next_turn_b6:
            setattr(mod, "next_turn", wrapped_next_turn_b6)
        if getattr(mod, "_handle_knockout", None) is prev_ko_b6:
            setattr(mod, "_handle_knockout", wrapped_ko_b6)

    # Stage 4 Batch 7 hooks: Cynthia's Roserade (+30), Victini (+10), Psyduck Damp, Neo Upper Energy, Bubbly Water Energy
    from src.cards.engine_cards.stage4_batch4 import is_pokemon_ability_suppressed
    from src.cards.engine_cards.stage4_batch7 import (
        has_damp_in_play,
        is_cynthias_pokemon,
        sync_neo_upper_and_bubbly,
    )

    prev_check_zones_b7 = StateChecker._check_zone_sizes
    prev_evolve_b7 = ptcg_reducer.reduce_evolve_pokemon_action
    prev_trigger_atk_b7 = ptcg_ability_handler.trigger_attack_abilities
    prev_player_actions_b7 = Player.get_actions

    def wrapped_check_zones_b7(self, state, player):
        sync_neo_upper_and_bubbly(state)
        return prev_check_zones_b7(self, state, player)

    def wrapped_evolve_b7(action, state):
        prev_evolve_b7(action, state)
        sync_neo_upper_and_bubbly(state)

    def wrapped_trigger_atk_b7(action, state):
        prev_trigger_atk_b7(action, state)
        if (
            isinstance(action, AttackAction)
            and action.target in ptcg_utils.opponent_active(state)
            and action.attack.damage > 0
        ):
            cur_p = ptcg_utils.current_player(state)
            board = list(cur_p.active) + list(cur_p.bench)
            if is_cynthias_pokemon(action.source):
                rose_bonus = sum(
                    int(getattr(m, "cynthia_damage_buff", 0))
                    for m in board
                    if getattr(m, "cynthia_damage_buff", 0) > 0 and not is_pokemon_ability_suppressed(m, state)
                )
                if rose_bonus > 0:
                    action.attack.damage += rose_bonus
            if (
                getattr(action.source, "cardType", None) == CardType.FIRE
                and getattr(action.source, "stage", Stage.BASIC) != Stage.BASIC
            ):
                vic_bonus = sum(
                    int(getattr(m, "fire_evo_damage_buff", 0))
                    for m in board
                    if getattr(m, "fire_evo_damage_buff", 0) > 0 and not is_pokemon_ability_suppressed(m, state)
                )
                if vic_bonus > 0:
                    action.attack.damage += vic_bonus

    def wrapped_player_actions_b7(self, state):
        sync_neo_upper_and_bubbly(state)
        actions = prev_player_actions_b7(self, state)
        if has_damp_in_play(state):
            actions = [
                a
                for a in actions
                if not (
                    isinstance(a, UseAbilityAction)
                    and getattr(getattr(a, "ability", None), "name", "") == "Cursed Blast"
                )
            ]
        return actions

    StateChecker._check_zone_sizes = wrapped_check_zones_b7
    ptcg_reducer.reduce_evolve_pokemon_action = wrapped_evolve_b7
    ptcg_ability_handler.trigger_attack_abilities = wrapped_trigger_atk_b7
    Player.get_actions = wrapped_player_actions_b7

    for mod_name, mod in list(sys.modules.items()):
        if mod is None:
            continue
        if not (mod_name.startswith("ptcg.") or mod_name.startswith("src.cards.engine_cards.")):
            continue
        if getattr(mod, "reduce_evolve_pokemon_action", None) is prev_evolve_b7:
            setattr(mod, "reduce_evolve_pokemon_action", wrapped_evolve_b7)
        if getattr(mod, "trigger_attack_abilities", None) is prev_trigger_atk_b7:
            setattr(mod, "trigger_attack_abilities", wrapped_trigger_atk_b7)

    # Official PTCG Setup Phase hook: Opening Coin Flip + First/Second choice -> Active Basic + optional Bench Basics
    class _TurnOrderChoice:
        def __init__(self, mode_key: str, label: str) -> None:
            self.mode_key = mode_key
            self.name = label
            self.id = f"MODE-{mode_key}"

    def wrapped_run_start_stage(self):
        from ptcg.core.action import PlayPokemonAction
        from ptcg.core.enums import Coin as _Coin
        from ptcg.core.reducer import (
            choose_card_actions,
            reduce_choose_card_actions,
            reduce_play_pokemon_action,
        )

        # 0. Official PTCG Opening Coin Flip BEFORE looking at hand or setting Active/Bench
        flip = ptcg_utils.flip_coin(self.gamestate)
        flip_winner = self.gamestate.player1 if flip == _Coin.HEAD else self.gamestate.player2
        flip_loser = self.gamestate.player2 if flip_winner is self.gamestate.player1 else self.gamestate.player1
        self.gamestate.turn = flip_winner.id
        self.gamestate._turn_order_choosing = True
        self.gamestate.auto_events.append(
            f"Opening coin flip: {flip_winner.id.name} won the flip and chooses who goes first."
        )

        order_opts = [
            _TurnOrderChoice("go_first", "Go First (Play Turn 1 — draw 1, no Supporter/Attack)"),
            _TurnOrderChoice("go_second", "Go Second (Play Turn 2 — Supporter & Attack allowed)"),
        ]
        order_actions = choose_card_actions(
            flip_winner.id,
            flip_winner.id,
            1,
            1,
            order_opts,
            tips="Opening Coin Flip Won! Choose whether to Go First or Go Second (before viewing your hand).",
        )
        order_pick = yield from reduce_choose_card_actions(order_actions, self.gamestate)
        self.gamestate._turn_order_choosing = False

        chose_first = bool(order_pick and getattr(order_pick[0], "mode_key", "go_first") == "go_first")
        first_id = flip_winner.id if chose_first else flip_loser.id
        self.gamestate._chosen_first_player_id = first_id
        self.gamestate.auto_events.append(
            f"{flip_winner.id.name} chose to go {'FIRST' if chose_first else 'SECOND'}. {first_id.name} will go first."
        )

        for player in [self.gamestate.player1, self.gamestate.player2]:
            self.gamestate.turn = player.id
            role_tag = "Going FIRST" if player.id == first_id else "Going SECOND"

            # 1. Required: Choose 1 Basic Pokemon for the Active Spot
            basic_pokemon = [
                card
                for card in player.hand
                if isinstance(card, PokemonCard) and card.stage == Stage.BASIC
            ]
            active_actions = choose_card_actions(
                player.id,
                player.id,
                1,
                1,
                basic_pokemon,
                tips=(
                    f"The game start ({role_tag}). "
                    "You should choose 1 basic Pokemon and put it onto active spot."
                ),
            )
            active_pick = yield from reduce_choose_card_actions(active_actions, self.gamestate)
            reduce_play_pokemon_action(
                PlayPokemonAction(player.id, active_pick[0], PokemonPosition.ACTIVE),
                self.gamestate,
            )

            # 2. Optional: Place additional Basic Pokemon from opening hand onto the Bench
            while len(player.bench) < int(getattr(player, "benchSize", 5)):
                remaining_basics = [
                    card
                    for card in player.hand
                    if isinstance(card, PokemonCard) and card.stage == Stage.BASIC
                ]
                if not remaining_basics:
                    break
                bench_actions = choose_card_actions(
                    player.id,
                    player.id,
                    0,
                    1,
                    remaining_basics,
                    indexed=True,
                    tips=(
                        f"Setup (Bench {len(player.bench)}/5 · {role_tag}): "
                        "Choose a Basic Pokemon from your hand to place onto your Bench, or finish setup."
                    ),
                )
                bench_pick = yield from reduce_choose_card_actions(bench_actions, self.gamestate)
                if not bench_pick:
                    break
                reduce_play_pokemon_action(
                    PlayPokemonAction(player.id, bench_pick[0], PokemonPosition.BENCH),
                    self.gamestate,
                )

        self.start_stage = False
        self._determine_first_player()
        self._log_game_start()

    PokemonTCG._run_start_stage = wrapped_run_start_stage

    # Playtest fixes: Universal Retreat Lock (Sob, Clutch, Bind Down, Shadow Bind) + Pokemon Checkup (Poison & Sleep)
    from ptcg.core.action import RetreatAction
    from ptcg.core.enums import Coin, SpecialCondition
    from ptcg.core.exceptions import GameTermination
    from src.cards.engine_cards.stage4_batch5 import is_damage_counters_blocked

    prev_reduce_atk_pt = ptcg_reducer.reduce_attack_action
    prev_next_turn_pt = ptcg_utils.next_turn
    prev_player_actions_pt = Player.get_actions

    def _is_mon_poisoned(mon) -> bool:
        return bool(
            getattr(mon, "_is_poisoned", False)
            or SpecialCondition.POISONED in getattr(mon, "specialConditions", set())
        )

    def _is_mon_asleep(mon) -> bool:
        return SpecialCondition.ASLEEP in getattr(mon, "specialConditions", set())

    def _is_mon_paralyzed(mon) -> bool:
        return SpecialCondition.PARALYZED in getattr(mon, "specialConditions", set())

    def _is_mon_confused(mon) -> bool:
        return SpecialCondition.CONFUSED in getattr(mon, "specialConditions", set())

    def _resolve_confusion_attack(action, state):
        attacker = getattr(action, "source", None)
        if attacker is None or not _is_mon_confused(attacker):
            return True
        if getattr(action, "_confusion_checked", False):
            return not getattr(action, "_confusion_failed", False)
        action._confusion_checked = True

        player = ptcg_utils.current_player(state)
        opp = ptcg_utils.opponent_player(state)
        if ptcg_utils.flip_coin(state) == Coin.HEAD:
            state.auto_events.append(f"Confusion: {attacker.name} flipped Heads — attack proceeds!")
            return True

        action._confusion_failed = True
        attacker.hp = int(attacker.hp) - 30
        state.auto_events.append(
            f"Confusion: {attacker.name} flipped Tails! Attack failed and "
            f"{attacker.name} took 30 self-damage ({max(0, attacker.hp)} HP left)."
        )
        if attacker.hp <= 0 and attacker in player.active:
            saved_turn = state.turn
            state.turn = opp.id
            try:
                yield from ptcg_reducer._handle_knockout(attacker, opp, player, state)
            finally:
                state.turn = saved_turn
        return False

    def _apply_checkup_ko(mon, owner, opp, state) -> None:
        was_active = mon in owner.active
        ptcg_utils.discard_pokemon(owner, mon)
        state.auto_events.append(f"Pokemon Checkup: {mon.name} was Knocked Out by Poison!")
        prize_n = min(len(opp.prize), int(getattr(mon, "prize", 1)))
        if prize_n > 0:
            taken = list(opp.prize[:prize_n])
            ptcg_utils.move_cards(
                taken,
                (opp.id, CardPosition.PRIZE),
                (opp.id, CardPosition.HAND),
                state,
            )
            opp.reward.apply_prize_card_reward(prize_n)
            state.auto_events.append(f"{opp.id.name} took {prize_n} Prize card(s) from Poison KO.")
            if len(opp.prize) == 0:
                state.termination_reason = "prizes"
                state.termination_loser = owner.id
                raise GameTermination
        if was_active:
            if not owner.bench:
                state.termination_reason = "no_pokemon"
                state.termination_loser = owner.id
                raise GameTermination
            repl = owner.bench[0]
            owner.bench.remove(repl)
            repl.position = PokemonPosition.ACTIVE
            repl.cardPosition = CardPosition.ACTIVE
            repl.index = 1
            for att in getattr(repl, "attachment", []):
                att.cardPosition = CardPosition.ACTIVE_ATTACHMENT
                att.index = 1
            owner.active.append(repl)
            for idx, bmon in enumerate(owner.bench, 1):
                bmon.cardPosition = CardPosition.BENCH
                bmon.index = idx
                for att in getattr(bmon, "attachment", []):
                    att.cardPosition = CardPosition.BENCH_ATTACHMENT
                    att.index = idx
            state.auto_events.append(f"{owner.id.name} promoted {repl.name} after Poison KO.")

    def _run_pokemon_checkup(state) -> None:
        # Official Checkup order: Poison damage on both Active Pokemon, Sleep flips, then Paralysis recovery
        sync_festival_grounds_status(state)
        sync_neo_upper_and_bubbly(state)
        ending_player = ptcg_utils.current_player(state)
        for owner, opp in ((state.player1, state.player2), (state.player2, state.player1)):
            if not owner.active:
                continue
            mon = owner.active[0]
            if _is_mon_poisoned(mon):
                mon.hp = int(mon.hp) - 10
                state.auto_events.append(f"Pokemon Checkup: {mon.name} took 10 Poison damage ({max(0, mon.hp)} HP left).")
                if mon.hp <= 0:
                    _apply_checkup_ko(mon, owner, opp, state)
                    continue
            if _is_mon_asleep(mon):
                if ptcg_utils.flip_coin(state) == Coin.HEAD:
                    if hasattr(mon, "specialConditions"):
                        mon.specialConditions.discard(SpecialCondition.ASLEEP)
                    state.auto_events.append(f"Pokemon Checkup: {mon.name} flipped Heads and woke up!")
                else:
                    state.auto_events.append(f"Pokemon Checkup: {mon.name} flipped Tails and remains Asleep.")
            if owner is ending_player and _is_mon_paralyzed(mon):
                if hasattr(mon, "specialConditions"):
                    mon.specialConditions.discard(SpecialCondition.PARALYZED)
                state.auto_events.append(f"Pokemon Checkup: {mon.name} recovered from Paralysis.")

    def wrapped_reduce_atk_retreat_lock(action, state, *args, **kwargs):
        if isinstance(action, AttackAction) and not getattr(action, "_confusion_checked", False):
            proceed = yield from _resolve_confusion_attack(action, state)
            if not proceed:
                if kwargs.get("auto_end_turn", True):
                    ptcg_utils.next_turn(state)
                return

        opp = ptcg_utils.opponent_player(state)
        target = getattr(action, "target", None)
        atk = getattr(action, "attack", None)
        atk_name = str(getattr(atk, "name", "") or "")
        atk_text = str(getattr(atk, "text", "") or "").lower()
        is_retreat_locker = (
            "can't retreat" in atk_text
            or "cannot retreat" in atk_text
            or atk_name in ("Sob", "Clutch", "Bind Down", "Shadow Bind")
        )
        next_turn_num = int(getattr(state, "turn_number", 0)) + 1
        target_was_active = target is not None and target in opp.active
        blocked_effect = (
            target is not None
            and is_damage_counters_blocked(target, state, from_ability=False)
        )

        yield from prev_reduce_atk_pt(action, state, *args, **kwargs)

        if is_retreat_locker and target_was_active and not blocked_effect and target in opp.active:
            target._retreat_locked_turn = next_turn_num
            state.auto_events.append(f"{target.name} can't retreat during its next turn ({atk_name}).")

    def wrapped_next_turn_checkup(state):
        _run_pokemon_checkup(state)
        prev_next_turn_pt(state)

    def wrapped_player_actions_status(self, state):
        actions = prev_player_actions_pt(self, state)
        if self.active:
            act_mon = self.active[0]
            retreat_locked = getattr(act_mon, "_retreat_locked_turn", None) == state.turn_number
            asleep = _is_mon_asleep(act_mon)
            paralyzed = _is_mon_paralyzed(act_mon)
            if retreat_locked or asleep or paralyzed:
                actions = [
                    a
                    for a in actions
                    if not (
                        isinstance(a, RetreatAction)
                        or ((asleep or paralyzed) and isinstance(a, AttackAction) and a.source is act_mon)
                    )
                ]
        return actions

    def wrapped_env_reduce_action(self):
        import inspect as _inspect

        action = yield
        source = action.source

        acting_player = ptcg_utils.current_player(self.gamestate)
        if (
            hasattr(action, "playerId")
            and action.playerId == acting_player.id
            and not isinstance(source, type(acting_player))
        ):
            acting_player.record_action(action)

        # Official PTCG Confusion rule: flip before ANY attack cost, target choice, or damage
        if isinstance(action, AttackAction) and _is_mon_confused(source):
            proceed = yield from _resolve_confusion_attack(action, self.gamestate)
            if not proceed:
                ptcg_utils.next_turn(self.gamestate)
                return

        if _inspect.isgeneratorfunction(source.reduce_action):
            yield from source.reduce_action(action, self.gamestate)
        else:
            source.reduce_action(action, self.gamestate)

    ptcg_reducer.reduce_attack_action = wrapped_reduce_atk_retreat_lock
    ptcg_utils.next_turn = wrapped_next_turn_checkup
    Player.get_actions = wrapped_player_actions_status
    PokemonTCG._reduce_action = wrapped_env_reduce_action

    # Universal coin-flip logging hook + initial-state auto_events flush
    orig_flip_coin = ptcg_utils.flip_coin
    orig_yield_initial_state = PokemonTCG._yield_initial_state

    def wrapped_flip_coin(state=None):
        before_len = len(state.auto_events) if state is not None and hasattr(state, "auto_events") else 0
        res = orig_flip_coin(state)
        if state is not None and hasattr(state, "auto_events"):
            added = state.auto_events[before_len:]
            has_coin_log = any("coin" in str(ev).lower() for ev in added)
            if not has_coin_log:
                side = "HEADS" if res == Coin.HEAD else "TAILS"
                state.auto_events.append(f"Coin flip: {side}.")
        return res

    def wrapped_yield_initial_state(self):
        result = orig_yield_initial_state(self)
        self.gamestate.auto_events = []
        return result

    ptcg_utils.flip_coin = wrapped_flip_coin
    PokemonTCG._yield_initial_state = wrapped_yield_initial_state

    for mod_name, mod in list(sys.modules.items()):
        if mod is None:
            continue
        if not (mod_name.startswith("ptcg.") or mod_name.startswith("src.cards.engine_cards.")):
            continue
        if getattr(mod, "reduce_attack_action", None) is prev_reduce_atk_pt:
            setattr(mod, "reduce_attack_action", wrapped_reduce_atk_retreat_lock)
        if getattr(mod, "next_turn", None) is prev_next_turn_pt:
            setattr(mod, "next_turn", wrapped_next_turn_checkup)
        if getattr(mod, "flip_coin", None) is orig_flip_coin:
            setattr(mod, "flip_coin", wrapped_flip_coin)

    _HOOKS_INSTALLED = True


def _make_printing_alias(base_cls: type[Card], set_code: str, number: str) -> type[Card]:
    padded = number.zfill(3) if number.isdigit() else number.upper()
    alias_id = f"{set_code.upper()}-{padded}"

    class _AliasedCard(base_cls):  # type: ignore[valid-type, misc]
        def __init__(self) -> None:
            super().__init__()
            self.set_name = set_code.upper()
            self.number = padded
            self.id = alias_id

    _AliasedCard.__name__ = f"{set_code.upper()}{padded}_{base_cls.__name__}"
    return _AliasedCard


def _register_class(card_cls: type[Card]) -> None:
    inst = card_cls()
    cid = inst.id
    registry._cards[cid] = card_cls
    registry._meta[cid] = _CardMeta(
        card_id=cid,
        name=inst.name,
        normalized_name=_normalize_name(inst.name),
        set_name=inst.set_name,
        number=inst.number,
        supertype=inst.superType,
        card_type=inst.cardType,
        trainer_type=getattr(inst, "trainerType", None),
        energy_type=getattr(inst, "energyType", None),
    )


def register_trainer_cards(force: bool = False) -> None:
    """Register audited overrides, custom H/I/J cards, and engine hooks into ptcg-engine."""
    global _REGISTERED
    if _REGISTERED and not force:
        return

    registry._ensure_loaded()

    from src.cards.engine_cards.stage2_batch2 import (
        DRI010Shaymin,
        MEG127RiskyRuins,
        POR062MeowthEX,
        POR071CrushingHammer,
        POR076Judge,
        POR081PokePad,
        POR084RosasEncouragement,
    )
    from src.cards.engine_cards.stage2_batch3 import (
        ASC112Riolu,
        ASC181AirBalloon,
        MEG072Makuhita,
        MEG073Hariyama,
        MEG074Lunatone,
        MEG075Solrock,
        MEG077MegaLucarioEX,
        MEG116FightingGong,
        MEG124PremiumPowerPro,
        MEG132WallysCompassion,
        SSP177GravityMountain,
    )
    from src.cards.engine_cards.stage4_batch2 import (
        C30066MewEX,
        CRI061Metagross,
        DLR088TalonflameEX,
        DRI078Zeraora,
        JTG056LilliesClefairyEXFixed,
        JTG151LilliesPearl,
        MEG104MegaKangaskhanEX,
        PBL041Annihilape,
        PFL094WondrousPatch,
        POR052Drapion,
        POR088TelepathicPsychicEnergy,
        SCR057Slowpoke,
        SCR058Slowking,
        SCR131AreaZeroUnderdepths,
        SCR135GlassTrumpet,
        SFA047Kyurem,
        SFA054AcademyAtNight,
        SFA063Powerglass,
        SSP056ChienPao,
        SSP076LatiasEXFixed,
        SSP111Passimian,
        TEF025IronLeavesEX,
        TEF145CiphermaniacsCodebreakingFixed,
        TWM064WellspringMaskOgerponEX,
        TWM166BoomerangEnergy,
    )
    from src.cards.engine_cards.stage4_batch3 import (
        BLK067GenesectEX,
        CRI080PrismTower,
        DLR015Smoliv,
        DLR016Dolliv,
        DLR080Azurill,
        DLR101TastyRiceBall,
        DRI011Dwebble,
        DRI012Crustle,
        DRI023ArbolivaEX,
        DRI164EnergyRecycler,
        DRI178TeamRocketsTransceiver,
        DRI180TeamRocketsWatchtowerFixed,
        JTG146BrocksScouting,
        JTG159SpikyEnergy,
        MEG008Chikorita,
        MEG009Bayleef,
        MEG010Meganium,
        MEG117ForestOfVitality,
        PBL046Drilbur,
        PBL065MegaExcadrillEX,
        PFL087Dawn,
        PFL091JumboIceCream,
        POR077LumioseCity,
        POR086GrowingGrassEnergy,
        SCR132Briar,
        SFA064XerosicsMachinations,
        SSP185PreciousTrolley,
        SVI186Pokegear30,
        TEF113Beldum,
        TEF114Metang,
        TEF146Eri,
        TWM143BugCatchingSet,
        TWM149FestivalGrounds,
        TWM155LanasAid,
        WHT084Hilda,
    )
    from src.cards.engine_cards.stage4_batch4 import (
        CRI070Patrat,
        DLR084MegaRayquazaEX,
        DLR090AdventureLantern,
        DLR094LegendaryPyroductLeft,
        DLR095LegendaryPyroductRight,
        DRI039EthansHoOhEX,
        DRI040Torchic,
        DRI041Combusken,
        JTG024BlazikenEX,
        MEG125RareCandyFixed,
        PFL014Moltres,
        PFL086Blowtorch,
        TWM039ChiYu,
        TWM077IronThornsEX,
        invalidate_stage2_cache,
    )
    from src.cards.engine_cards.stage4_batch5 import (
        ASC197NighttimeMine,
        BLK040Elgyem,
        DRI168SacredAsh,
        JTG120Dunsparce,
        JTG121DudunsparceEX,
        MEG054Abra,
        MEG055Kadabra,
        MEG056Alakazam,
        PBL005Poltchageist,
        PBL006Sinistcha,
        PBL033Shuppet,
        PBL034Banette,
        PBL039Dhelmise,
        PBL078Gwynn,
        PFL085BattleCage,
        SFA040Genesect,
        SSP169CounterGain,
        SSP175DuskBall,
        SSP191EnrichingEnergy,
        TEF147ExplorersGuidance,
        TEF157PrimeCatcherFixed,
        TWM080Abra,
        TWM141BloodmoonUrsalunaEXFixed,
        TWM167LegacyEnergy,
        WHT086IgnitionEnergy,
    )
    from src.cards.engine_cards.stage4_batch6 import (
        ASC127TeamRocketsHonchkrow,
        ASC212ToolScrapper,
        DRI051TeamRocketsArticuno,
        DRI127TeamRocketsMurkrow,
        DRI153TeamRocketsPorygon,
        DRI154TeamRocketsPorygon2,
        DRI170TeamRocketsArcher,
        DRI171TeamRocketsAriana,
        DRI173TeamRocketsFactory,
        DRI174TeamRocketsGiovanni,
        DRI177TeamRocketsProton,
        DRI182TeamRocketsEnergy,
        PBL077GladionsFinalBattle,
        PFL060Carvanha,
        PFL061MegaSharpedoEX,
        PFL067Toxel,
        PFL068Toxtricity,
        PRE021Seaking,
        PRE127RotoStick,
        SSP183MiracleHeadset,
        TEF023Rellor,
        TEF024Rabsca,
        TWM014Grookey,
        TWM015Thwackey,
        TWM017Applin,
        TWM018Dipplin,
        TWM044Goldeen,
        TWM126Applin,
        TWM154Kieran,
        WHT080BraveBangle,
    )
    from src.cards.engine_cards.stage4_batch7 import (
        ASC039Psyduck,
        ASC046Snorunt,
        ASC047MegaFroslassEX,
        CRI084BubblyWaterEnergy,
        DRI007CynthiasRoselia,
        DRI008CynthiasRoserade,
        DRI032EthansCyndaquil,
        DRI033EthansQuilava,
        DRI034EthansTyphlosion,
        DRI102CynthiasGible,
        DRI103CynthiasGabite,
        DRI104CynthiasGarchompEX,
        DRI129CynthiasSpiritomb,
        DRI162CynthiasPowerWeight,
        DRI165EthansAdventure,
        JTG156RedeemableTicket,
        MEG001Bulbasaur,
        MEG002Ivysaur,
        MEG003MegaVenusaurEX,
        MEG012Celebi,
        POR020Staryu,
        POR021MegaStarmieEX,
        POR072EnergySearch,
        POR087RockyFightingEnergy,
        PRE086Regigigas,
        SFA006TapuBulu,
        SSP021Victini,
        SSP189TeraOrb,
        TEF160Salvatore,
        TEF162NeoUpperEnergy,
        TWM157Lucian,
        TWM162ScoopUpCyclone,
    )
    from src.cards.engine_cards.stage4_nzoroark import (
        ASC155NsZekrom,
        CRI082SpecialRedCard,
        DRI176TeamRocketsPetrel,
        JTG026NsDarumaka,
        JTG027NsDarmanitan,
        JTG097NsZorua,
        JTG098NsZoroarkEX,
        JTG116NsReshiram,
        JTG143BlackBeltsTraining,
        JTG152NsCastle,
        JTG153NsPPUp,
        MEG088Yveltal,
        PRE095BindingMochi,
        SFA039PecharuntEX,
        SSP170Cyrano,
        TEF152HerosCape,
        TWM131Tatsugiri,
    )
    from src.cards.engine_cards.stage2_overrides import (
        SCR133CrispinFixed,
        SFA092FezandipitiEXFixed,
        TEF128DunsparceFixed,
        TEF129DudunsparceFixed,
        TEF144BuddyBuddyPoffinFixed,
        TWM095MunkidoriFixed,
        TWM165UnfairStampFixed,
        TWM200DragapultEXFixed,
    )

    for cls in (
        # Batch 1 overrides
        TWM200DragapultEXFixed,
        TWM095MunkidoriFixed,
        TEF129DudunsparceFixed,
        TEF128DunsparceFixed,
        SFA092FezandipitiEXFixed,
        SCR133CrispinFixed,
        TWM165UnfairStampFixed,
        TEF144BuddyBuddyPoffinFixed,
        # Batch 2 cards
        POR062MeowthEX,
        DRI010Shaymin,
        POR084RosasEncouragement,
        POR076Judge,
        POR081PokePad,
        POR071CrushingHammer,
        MEG127RiskyRuins,
        # Batch 3 cards
        ASC112Riolu,
        MEG077MegaLucarioEX,
        MEG072Makuhita,
        MEG073Hariyama,
        MEG075Solrock,
        MEG074Lunatone,
        MEG132WallysCompassion,
        MEG116FightingGong,
        MEG124PremiumPowerPro,
        ASC181AirBalloon,
        SSP177GravityMountain,
        # Stage 4 Batch 1: N's Zoroark ex
        JTG097NsZorua,
        JTG098NsZoroarkEX,
        ASC155NsZekrom,
        JTG026NsDarumaka,
        JTG027NsDarmanitan,
        JTG116NsReshiram,
        MEG088Yveltal,
        TWM131Tatsugiri,
        SFA039PecharuntEX,
        SSP170Cyrano,
        DRI176TeamRocketsPetrel,
        JTG143BlackBeltsTraining,
        JTG153NsPPUp,
        CRI082SpecialRedCard,
        PRE095BindingMochi,
        TEF152HerosCape,
        JTG152NsCastle,
        # Stage 4 Batch 2: Basic Box & Slowking
        JTG056LilliesClefairyEXFixed,
        SSP076LatiasEXFixed,
        TEF145CiphermaniacsCodebreakingFixed,
        MEG104MegaKangaskhanEX,
        TEF025IronLeavesEX,
        SSP111Passimian,
        SSP056ChienPao,
        TWM064WellspringMaskOgerponEX,
        DLR088TalonflameEX,
        SCR135GlassTrumpet,
        JTG151LilliesPearl,
        SCR131AreaZeroUnderdepths,
        SCR057Slowpoke,
        SCR058Slowking,
        SFA047Kyurem,
        CRI061Metagross,
        PBL041Annihilape,
        POR052Drapion,
        DRI078Zeraora,
        C30066MewEX,
        PFL094WondrousPatch,
        SFA063Powerglass,
        SFA054AcademyAtNight,
        POR088TelepathicPsychicEnergy,
        TWM166BoomerangEnergy,
        # Stage 4 Batch 3: Mega Excadrill ex, Crustle, Ogerpon Meganium
        TEF113Beldum,
        TEF114Metang,
        PBL046Drilbur,
        PBL065MegaExcadrillEX,
        BLK067GenesectEX,
        JTG146BrocksScouting,
        DRI178TeamRocketsTransceiver,
        SVI186Pokegear30,
        SSP185PreciousTrolley,
        DRI164EnergyRecycler,
        DRI180TeamRocketsWatchtowerFixed,
        DRI011Dwebble,
        DRI012Crustle,
        DLR080Azurill,
        WHT084Hilda,
        TEF146Eri,
        SFA064XerosicsMachinations,
        PFL091JumboIceCream,
        DLR101TastyRiceBall,
        CRI080PrismTower,
        TWM149FestivalGrounds,
        POR077LumioseCity,
        JTG159SpikyEnergy,
        POR086GrowingGrassEnergy,
        MEG008Chikorita,
        MEG009Bayleef,
        MEG010Meganium,
        DLR015Smoliv,
        DLR016Dolliv,
        DRI023ArbolivaEX,
        PFL087Dawn,
        TWM155LanasAid,
        SCR132Briar,
        TWM143BugCatchingSet,
        MEG117ForestOfVitality,
        # Stage 4 Batch 4: Dragapult Dusknoir, Dragapult Blaziken, Mega Rayquaza ex
        CRI070Patrat,
        PFL014Moltres,
        DRI040Torchic,
        DRI041Combusken,
        JTG024BlazikenEX,
        TWM039ChiYu,
        MEG125RareCandyFixed,
        DLR084MegaRayquazaEX,
        DRI039EthansHoOhEX,
        TWM077IronThornsEX,
        DLR090AdventureLantern,
        PFL086Blowtorch,
        DLR094LegendaryPyroductLeft,
        DLR095LegendaryPyroductRight,
        # Stage 4 Batch 5: Alakazam Dudunsparce, Talonflame Dusknoir, Hide 'n' Sneak (Dhelmise)
        MEG054Abra,
        TWM080Abra,
        MEG055Kadabra,
        MEG056Alakazam,
        JTG120Dunsparce,
        BLK040Elgyem,
        SFA040Genesect,
        DRI168SacredAsh,
        SSP169CounterGain,
        ASC197NighttimeMine,
        PFL085BattleCage,
        SSP191EnrichingEnergy,
        TWM141BloodmoonUrsalunaEXFixed,
        SSP175DuskBall,
        TEF157PrimeCatcherFixed,
        WHT086IgnitionEnergy,
        PBL005Poltchageist,
        PBL006Sinistcha,
        PBL039Dhelmise,
        PBL033Shuppet,
        PBL034Banette,
        JTG121DudunsparceEX,
        TEF147ExplorersGuidance,
        PBL078Gwynn,
        TWM167LegacyEnergy,
        # Stage 4 Batch 6: Team Rocket's Honchkrow, Festival Lead, Mega Sharpedo ex
        DRI127TeamRocketsMurkrow,
        ASC127TeamRocketsHonchkrow,
        DRI153TeamRocketsPorygon,
        DRI154TeamRocketsPorygon2,
        DRI051TeamRocketsArticuno,
        DRI170TeamRocketsArcher,
        DRI171TeamRocketsAriana,
        DRI177TeamRocketsProton,
        DRI174TeamRocketsGiovanni,
        PRE127RotoStick,
        SSP183MiracleHeadset,
        WHT080BraveBangle,
        DRI173TeamRocketsFactory,
        DRI182TeamRocketsEnergy,
        TWM017Applin,
        TWM126Applin,
        TWM018Dipplin,
        TWM014Grookey,
        TWM015Thwackey,
        TWM044Goldeen,
        PRE021Seaking,
        TEF023Rellor,
        TEF024Rabsca,
        PBL077GladionsFinalBattle,
        TWM154Kieran,
        ASC212ToolScrapper,
        PFL060Carvanha,
        PFL061MegaSharpedoEX,
        PFL067Toxel,
        PFL068Toxtricity,
        # Stage 4 Batch 7: Cynthia's Garchomp ex, Ethan's Typhlosion, Mega Venusaur ex, Mega Starmie ex
        DRI102CynthiasGible,
        DRI103CynthiasGabite,
        DRI104CynthiasGarchompEX,
        DRI007CynthiasRoselia,
        DRI008CynthiasRoserade,
        ASC039Psyduck,
        DRI129CynthiasSpiritomb,
        DRI162CynthiasPowerWeight,
        POR087RockyFightingEnergy,
        TEF162NeoUpperEnergy,
        DRI032EthansCyndaquil,
        DRI033EthansQuilava,
        DRI034EthansTyphlosion,
        SSP021Victini,
        DRI165EthansAdventure,
        JTG156RedeemableTicket,
        MEG001Bulbasaur,
        MEG002Ivysaur,
        MEG003MegaVenusaurEX,
        MEG012Celebi,
        SFA006TapuBulu,
        PRE086Regigigas,
        SSP189TeraOrb,
        TWM162ScoopUpCyclone,
        ASC046Snorunt,
        ASC047MegaFroslassEX,
        POR020Staryu,
        POR021MegaStarmieEX,
        TEF160Salvatore,
        TWM157Lucian,
        POR072EnergySearch,
        CRI084BubblyWaterEnergy,
    ):
        _register_class(cls)

    alias_specs = [
        ("TWM-200", "TWM", "130"),   # Dragapult ex
        ("PRE-004", "ASC", "016"),   # Budew
        ("SFA-092", "ASC", "142"),   # Fezandipiti ex
        ("ASC-192", "MEG", "119"),   # Lillie's Determination
        ("POR-062", "POR", "121"),   # Meowth ex SIR
        ("DRI-010", "DRI", "185"),   # Shaymin IR
        ("POR-084", "POR", "123"),   # Rosa's Encouragement SIR
        ("POR-076", "SVI", "176"),   # Judge
        ("POR-081", "ASC", "198"),   # Poke Pad
        ("POR-071", "SVI", "168"),   # Crushing Hammer
        ("ASC-112", "MEG", "076"),   # Riolu
        ("MEG-077", "MEG", "160"),   # Mega Lucario ex UR
        ("MEG-077", "MEG", "179"),   # Mega Lucario ex SIR
        ("MEG-077", "MEG", "188"),   # Mega Lucario ex MUR
        ("MEG-075", "ASC", "106"),   # Solrock
        ("MEG-074", "ASC", "105"),   # Lunatone
        ("MEG-132", "MEG", "186"),   # Wally's Compassion SIR
        ("MEG-116", "ASC", "187"),   # Fighting Gong
        ("MEG-124", "ASC", "199"),   # Premium Power Pro
        ("SSP-177", "SSP", "250"),   # Gravity Mountain Gold
        ("SVI-173", "MEG", "115"),   # Energy Switch
        ("DRI-180", "ASC", "210"),   # Team Rocket Watchtower override
        ("SFA-018", "PRE", "035"),   # Duskull PRE reprint
        ("SFA-019", "PRE", "036"),   # Dusclops PRE reprint
        ("SFA-020", "PRE", "037"),   # Dusknoir PRE reprint
        ("MEG-125", "PAF", "089"),   # Fixed Rare Candy override
    ]
    for base_id, alias_set, alias_num in alias_specs:
        base_cls = registry.get(base_id)
        if base_cls is not None:
            _register_class(_make_printing_alias(base_cls, alias_set, alias_num))

    _install_engine_hooks()

    if hasattr(CardList, "_cached"):
        CardList._cached = None  # type: ignore[attr-defined]

    invalidate_stage2_cache()
    _REGISTERED = True
