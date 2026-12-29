from __future__ import annotations
from ptcg.core.card import Card
import inspect

import copy

from ptcg.core.ability import ActiveAbility, PassiveAbility
from ptcg.core.ability_handler import trigger_attack_abilities
from ptcg.core.action import (
    AttackAction,
    EffectAction,
    EvolvePokemonAction,
    PlayPokemonAction,
    UseAbilityAction,
    UseItemAction,
    UseSupporterAction,
    choose_card_actions,
)
from ptcg.core.attack import Attack
from ptcg.core.card import ItemCard, PokemonCard, SupporterCard
from ptcg.core.effect import Effect
from ptcg.core.enums import (
    AbilityTrigger,
    AbilityType,
    CardPosition,
    CardTag,
    CardType,
    Coin,
    EnergyType,
    PokemonPosition,
    PokemonRule,
    PokemonType,
    SpecialCondition,
    Stage,
    SuperType,
)
from ptcg.core.reducer import (
    _calculate_damage,
    _force_active_replacement,
    _handle_knockout,
    reduce_attack_action,
    reduce_attack_damage,
    reduce_choose_card_actions,
    reduce_effect_action,
    reduce_evolve_pokemon_action,
    reduce_play_pokemon_action,
)
from ptcg.utils.utils import (
    check_energy,
    current_all_pokemon,
    current_player,
    flip_coin,
    move_cards,
    next_turn,
    opponent_active,
    opponent_all_pokemon,
    opponent_player,
    shuffle_cards,
)


def _pokemon_max_hp(pokemon: PokemonCard) -> int:
    return int(getattr(pokemon, "max_hp", type(pokemon)().hp))


class TWM200DragapultEXFixed(PokemonCard):
    """Dragapult ex with simultaneous-KO Phantom Dive resolution."""

    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TWM"
        self.number = "200"
        self.id = f"{self.set_name}-{self.number}"
        self.name = "Dragapult ex"
        self.hp = 320
        self.max_hp = 320
        self.pokemonType = PokemonType.EX
        self.pokemonRule = PokemonRule.TERA
        self.stage = Stage.STAGE_2
        self.cardType = CardType.DRAGON
        self.retreat = [CardType.COLORLESS]
        self.weakness = []
        self.resistance = []
        self.prize = 2

        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Drakloak", "Dreepy"]
        self.evolved = []

        self.attacks = [
            Attack({"name": "Jet Headbutt", "damage": 70, "cost": [CardType.COLORLESS], "text": ""}),
            Attack(
                {
                    "name": "Phantom Dive",
                    "damage": 200,
                    "cost": [CardType.FIRE, CardType.PSYCHIC],
                    "text": "Put 6 damage counters on your opponent's Benched Pokémon in any way you like.",
                }
            ),
        ]

        self.ability = [
            PassiveAbility(
                {
                    "name": "Tera",
                    "abilityType": AbilityType.PASSIVE_ABILITY,
                    "abilityTrigger": AbilityTrigger.ATTACKED,
                    "onceUsedPerTurn": False,
                    "text": (
                        "As long as this Pokémon is on your Bench, prevent all damage done to "
                        "this Pokémon by attacks (both yours and your opponent's)."
                    ),
                }
            )
        ]

    def get_actions(self, state):
        actions = []
        if self.position == PokemonPosition.ACTIVE:
            targets = opponent_active(state)
            for attack in self.attacks:
                if check_energy(list(attack.cost), list(self.energy)):
                    actions.extend(AttackAction(state.turn, self, attack, target) for target in targets)
        return actions

    def use_ability(self, action, state):
        if (
            isinstance(action, AttackAction)
            and self.position == PokemonPosition.BENCH
            and action.target == self
        ):
            action.attack.damage = 0

    def reduce_action(self, action, state):
        if isinstance(action, EvolvePokemonAction):
            reduce_evolve_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            if action.attack.name == "Jet Headbutt":
                yield from reduce_attack_action(action, state)
                return

            player = current_player(state)
            opponent = opponent_player(state)

            # 1. Apply 200 damage to Active without triggering KO/promotion yet
            trigger_attack_abilities(action, state)
            damage = _calculate_damage(self, action.target, action.attack.damage, state)
            player.reward.apply_damage_dealt_reward(damage)
            action.target.hp -= damage

            # 2. Place 6 damage counters on opponent's Bench before checking KOs
            # Respect attack-effect protection (Team Rocket's Articuno Repelling Veil, Rabsca, Battle Cage, Mist Energy, etc.)
            from src.cards.engine_cards.stage4_batch5 import is_damage_counters_blocked

            eligible_bench = [
                m for m in opponent.bench if not is_damage_counters_blocked(m, state, from_ability=False)
            ]
            if opponent.bench and not eligible_bench:
                state.auto_events.append(
                    "Phantom Dive: Opponent's Benched Pokemon are protected from attack effects (0 damage counters placed)."
                )
            else:
                for _ in range(6):
                    eligible_bench = [
                        m for m in opponent.bench if not is_damage_counters_blocked(m, state, from_ability=False)
                    ]
                    if not eligible_bench:
                        break
                    tips = (
                        "You used Phantom Dive. Choose 1 of your opponent's Benched Pokémon "
                        "to put 1 damage counter on."
                    )
                    pick_actions = choose_card_actions(
                        player.id,
                        opponent.id,
                        1,
                        1,
                        eligible_bench,
                        indexed=True,
                        tips=tips,
                        source=self,
                    )
                    chosen = yield from reduce_choose_card_actions(pick_actions, state)
                    if chosen and not is_damage_counters_blocked(chosen[0], state, from_ability=False):
                        eff_action = EffectAction(player.id, self, Effect(1), chosen[0])
                        trigger_attack_abilities(eff_action, state)
                        counter_dmg = eff_action.effect.dc * 10
                        player.reward.apply_damage_dealt_reward(counter_dmg)
                        chosen[0].hp -= counter_dmg

            # 3. Resolve all simultaneous KOs: Bench KOs first, then Active KO
            benched_kos = [mon for mon in list(opponent.bench) if mon.hp <= 0]
            for mon in benched_kos:
                if mon in opponent.bench:
                    yield from _handle_knockout(mon, player, opponent, state)

            active_kos = [mon for mon in list(opponent.active) if mon.hp <= 0]
            for mon in active_kos:
                if mon in opponent.active:
                    yield from _handle_knockout(mon, player, opponent, state)

            next_turn(state)




class _AdrenaBrainCounterChoice(Card):
    """Virtual choice token for selecting 1, 2, or 3 damage counters in Adrena-Brain."""

    def __init__(self, count: int) -> None:
        super().__init__()
        self.damage_counters = int(count)
        self.id = f"ADRENA-{count}"
        noun = "counter" if count == 1 else "counters"
        self.name = f"Move {count} damage {noun} ({count * 10} dmg)"

    def get_actions(self, state):
        return []

    def reduce_action(self, action, state):
        return None

class TWM095MunkidoriFixed(PokemonCard):
    """Munkidori with accurate Adrena-Brain damage-counter math and Mind Bend Confusion."""

    def __init__(self) -> None:
        super().__init__()
        self.name = "Munkidori"
        self.set_name = "TWM"
        self.number = "095"
        self.id = f"{self.set_name}-{self.number}"

        self.hp = 110
        self.max_hp = 110
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.PSYCHIC

        self.retreat = [CardType.COLORLESS]
        self.weakness = [CardType.DARK]
        self.resistance = [CardType.FIGHTING]
        self.prize = 1

        self.energy = []
        self.attachment = []
        self.evolved = []
        self.evolveFrom = []

        self.attacks = [
            Attack(
                {
                    "name": "Mind Bend",
                    "damage": 60,
                    "cost": [CardType.PSYCHIC, CardType.COLORLESS],
                    "text": "Your opponent's Active Pokémon is now Confused.",
                }
            )
        ]

        self.abilityUsed = False
        self.ability = [
            ActiveAbility(
                {
                    "name": "Adrena-Brain",
                    "abilityType": AbilityType.ACTIVE_ABILITY,
                    "onceUsedPerTurn": False,
                    "text": (
                        "Once during your turn, if this Pokémon has any Darkness Energy attached, "
                        "you may move up to 3 damage counters from 1 of your Pokémon to 1 of "
                        "your opponent's Pokémon."
                    ),
                }
            )
        ]

    def _has_darkness_energy(self) -> bool:
        return CardType.DARK in self.energy

    @staticmethod
    def _damaged_allies(state) -> list[PokemonCard]:
        return [
            mon for mon in current_all_pokemon(state)
            if (_pokemon_max_hp(mon) - mon.hp) >= 10
        ]

    def get_actions(self, state):
        actions = []
        if self.position == PokemonPosition.ACTIVE:
            for attack in self.attacks:
                if check_energy(list(attack.cost), list(self.energy)):
                    for target in opponent_active(state):
                        actions.append(AttackAction(state.turn, self, attack, target))

        if (
            not self.abilityUsed
            and self._has_darkness_energy()
            and self._damaged_allies(state)
            and opponent_all_pokemon(state)
        ):
            from src.cards.engine_cards.stage4_batch5 import is_damage_counters_blocked

            if any(
                not is_damage_counters_blocked(m, state, from_ability=True)
                for m in opponent_all_pokemon(state)
            ):
                actions.append(UseAbilityAction(state.turn, self, self.ability[0]))

        return actions

    def _orig_reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            reduce_play_pokemon_action(action, state)

        elif isinstance(action, AttackAction):
            opponent = opponent_player(state)
            defender = action.target
            yield from reduce_attack_action(action, state, auto_end_turn=False)
            if (
                not getattr(action, "_confusion_failed", False)
                and defender in opponent.active
                and defender.hp > 0
            ):
                from src.cards.engine_cards.stage4_batch3 import has_festival_grounds
                from src.cards.engine_cards.stage4_batch5 import is_damage_counters_blocked

                fg_immune = has_festival_grounds(state) and bool(getattr(defender, "energy", []))
                if fg_immune or is_damage_counters_blocked(defender, state, from_ability=False):
                    state.auto_events.append(
                        f"{defender.name} is protected from Mind Bend's Confusion effect."
                    )
                else:
                    if not hasattr(defender, "specialConditions") or defender.specialConditions is None:
                        defender.specialConditions = set()
                    defender.specialConditions.discard(SpecialCondition.ASLEEP)
                    defender.specialConditions.discard(SpecialCondition.PARALYZED)
                    defender.specialConditions.add(SpecialCondition.CONFUSED)
                    defender.specialCondition = SpecialCondition.CONFUSED
                    state.auto_events.append(f"{defender.name} is now Confused (Mind Bend).")
            next_turn(state)

        elif isinstance(action, UseAbilityAction):
            player = current_player(state)
            opponent = opponent_player(state)

            damaged_allies = self._damaged_allies(state)
            opp_pokemon = opponent_all_pokemon(state)
            if not damaged_allies or not opp_pokemon:
                return

            tips = "You used Adrena-Brain. Choose 1 of your damaged Pokémon to move damage counters from."
            src_actions = choose_card_actions(
                player.id, player.id, 1, 1, damaged_allies, indexed=True, tips=tips, source=self
            )
            source = (yield from reduce_choose_card_actions(src_actions, state))[0]

            tips = "Choose 1 of your opponent's Pokémon to move up to 3 damage counters onto."
            tgt_actions = choose_card_actions(
                player.id, opponent.id, 1, 1, opp_pokemon, indexed=True, tips=tips, source=self
            )
            target = (yield from reduce_choose_card_actions(tgt_actions, state))[0]

            max_hp = _pokemon_max_hp(source)
            available_counters = max(0, (max_hp - source.hp) // 10)
            moved = min(3, available_counters)
            if moved > 0:
                source.hp = min(max_hp, source.hp + moved * 10)
                yield from reduce_effect_action(
                    EffectAction(player.id, self, Effect(moved), target), state
                )

            self.abilityUsed = True

    def reduce_action(self, action, state):
        from ptcg.core.action import UseAbilityAction, choose_card_actions
        from ptcg.core.reducer import _handle_knockout, reduce_choose_card_actions
        from ptcg.utils.utils import current_all_pokemon, current_player, opponent_player

        if not isinstance(action, UseAbilityAction):
            res = self._orig_reduce_action(action, state)
            if inspect.isgenerator(res):
                yield from res
            return

        player = current_player(state)
        opponent = opponent_player(state)
        damaged_allies = [
            m for m in current_all_pokemon(state)
            if int(getattr(m, 'max_hp', type(m)().hp)) - int(m.hp) > 0
        ]
        from src.cards.engine_cards.stage4_batch5 import is_damage_counters_blocked

        opp_mons = [
            m for m in (list(opponent.active) + list(opponent.bench))
            if not is_damage_counters_blocked(m, state, from_ability=True)
        ]
        if not damaged_allies or not opp_mons:
            self.abilityUsed = True
            return

        src_spec = choose_card_actions(
            player.id,
            player.id,
            1,
            1,
            damaged_allies,
            indexed=True,
            tips='Adrena-Brain: Choose 1 of your Pokemon to move damage counters from.',
            source=self,
        )
        src_mon = (yield from reduce_choose_card_actions(src_spec, state))[0]

        dst_spec = choose_card_actions(
            player.id,
            opponent.id,
            1,
            1,
            opp_mons,
            indexed=True,
            tips="Adrena-Brain: Choose 1 of your opponent's Pokemon to move damage counters to.",
            source=self,
        )
        dst_mon = (yield from reduce_choose_card_actions(dst_spec, state))[0]

        src_max_hp = int(getattr(src_mon, 'max_hp', type(src_mon)().hp))
        avail_counters = max(0, (src_max_hp - int(src_mon.hp)) // 10)
        max_counters = min(3, avail_counters)
        if max_counters <= 0:
            self.abilityUsed = True
            return

        if max_counters == 1:
            counters_to_move = 1
        else:
            amt_options = [_AdrenaBrainCounterChoice(c) for c in range(max_counters, 0, -1)]
            amt_spec = choose_card_actions(
                player.id,
                player.id,
                1,
                1,
                amt_options,
                indexed=False,
                tips=f'Adrena-Brain: Choose how many damage counters to move from {src_mon.name} to {dst_mon.name} (up to {max_counters}).',
                source=self,
            )
            picked_amt = (yield from reduce_choose_card_actions(amt_spec, state))[0]
            counters_to_move = int(picked_amt.damage_counters)

        move_dmg = counters_to_move * 10
        src_mon.hp = min(src_max_hp, int(src_mon.hp) + move_dmg)
        dst_mon.hp = int(dst_mon.hp) - move_dmg
        self.abilityUsed = True

        if dst_mon.hp <= 0:
            yield from _handle_knockout(dst_mon, player, opponent, state)


class TEF129DudunsparceFixed(PokemonCard):
    """Dudunsparce (1 Prize) with full Dunsparce evolution-line shuffle on Run Away Draw."""

    def __init__(self) -> None:
        super().__init__()
        self.name = "Dudunsparce"
        self.set_name = "TEF"
        self.number = "129"
        self.id = f"{self.set_name}-{self.number}"

        self.hp = 140
        self.max_hp = 140
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.STAGE_1
        self.cardType = CardType.COLORLESS

        self.retreat = [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.FIGHTING]
        self.resistance = []
        self.prize = 1

        self.energy = []
        self.attachment = []
        self.evolved = []
        self.evolveFrom = ["Dunsparce"]

        self.attacks = [
            Attack(
                {
                    "name": "Land Crush",
                    "damage": 90,
                    "cost": [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS],
                    "text": "",
                }
            )
        ]

        self.abilityUsed = False
        self.ability = [
            ActiveAbility(
                {
                    "name": "Run Away Draw",
                    "abilityType": AbilityType.ACTIVE_ABILITY,
                    "onceUsedPerTurn": False,
                    "text": (
                        "Once during your turn, you may draw 3 cards. If you drew any cards in "
                        "this way, shuffle this Pokémon and all attached cards into your deck."
                    ),
                }
            )
        ]

    def get_actions(self, state):
        actions = []
        player = current_player(state)

        if self.position == PokemonPosition.ACTIVE:
            for attack in self.attacks:
                if check_energy(list(attack.cost), list(self.energy)):
                    for target in opponent_active(state):
                        actions.append(AttackAction(state.turn, self, attack, target))

        if not self.abilityUsed and len(player.left) > 0:
            actions.append(UseAbilityAction(state.turn, self, self.ability[0]))

        return actions

    def reduce_action(self, action, state):
        if isinstance(action, EvolvePokemonAction):
            reduce_evolve_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            yield from reduce_attack_action(action, state)
        elif isinstance(action, UseAbilityAction):
            player = current_player(state)
            was_active = self.position == PokemonPosition.ACTIVE

            draw_count = min(3, len(player.left))
            if draw_count == 0:
                self.abilityUsed = True
                return

            move_cards(
                player.left[:draw_count],
                (player.id, CardPosition.LEFT),
                (player.id, CardPosition.HAND),
                state,
            )

            # Remove Dudunsparce from play
            if was_active:
                player.active.remove(self)
            else:
                player.bench.remove(self)
                for idx, mon in enumerate(player.bench):
                    mon.index = idx + 1

            # Shuffle fresh copies of Dudunsparce, its evolved basics (Dunsparce), and attachments
            raw_cards = [self] + list(self.evolved) + list(self.attachment)
            for orig in raw_cards:
                fresh = type(orig)()
                fresh.cardPosition = CardPosition.LEFT
                player.left.append(fresh)

            self.position = None
            self.energy = []
            self.attachment = []
            self.evolved = []
            shuffle_cards(player.left, state)

            if was_active:
                yield from _force_active_replacement(player, state, state.turn)

            self.abilityUsed = True


class TEF128DunsparceFixed(PokemonCard):
    """Dunsparce TEF-128 with accurate [C][C] Dig cost and heads protection."""

    def __init__(self) -> None:
        super().__init__()
        self.name = "Dunsparce"
        self.set_name = "TEF"
        self.number = "128"
        self.id = f"{self.set_name}-{self.number}"

        self.hp = 60
        self.max_hp = 60
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.COLORLESS

        self.retreat = []
        self.weakness = [CardType.FIGHTING]
        self.resistance = []
        self.prize = 1

        self.energy = []
        self.attachment = []
        self.evolved = []
        self.evolveFrom = []
        self.dig_protected_turn: int | None = None

        self.attacks = [
            Attack({"name": "Gnaw", "damage": 10, "cost": [CardType.COLORLESS], "text": ""}),
            Attack(
                {
                    "name": "Dig",
                    "damage": 30,
                    "cost": [CardType.COLORLESS, CardType.COLORLESS],
                    "text": (
                        "Flip a coin. If heads, during your opponent's next turn, prevent all "
                        "damage from and effects of attacks done to this Pokémon."
                    ),
                }
            ),
        ]

        self.ability = [
            PassiveAbility(
                {
                    "name": "Dig Protection",
                    "abilityType": AbilityType.PASSIVE_ABILITY,
                    "abilityTrigger": AbilityTrigger.ATTACKED,
                    "onceUsedPerTurn": False,
                    "text": "Internal hook for Dig attack protection.",
                }
            )
        ]

    def get_actions(self, state):
        actions = []
        if self.position == PokemonPosition.ACTIVE:
            for attack in self.attacks:
                if check_energy(list(attack.cost), list(self.energy)):
                    for target in opponent_active(state):
                        actions.append(AttackAction(state.turn, self, attack, target))
        return actions

    def use_ability(self, action, state):
        if self.dig_protected_turn != state.turn_number or action.target is not self:
            return
        if isinstance(action, AttackAction):
            action.attack.damage = 0
        elif isinstance(action, EffectAction):
            action.effect.dc = 0
            action.effect.specialCondition = None

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            reduce_play_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            if action.attack.name == "Dig":
                heads = flip_coin(state) == Coin.HEAD
                yield from reduce_attack_action(action, state, auto_end_turn=False)
                next_turn(state)
                if heads:
                    self.dig_protected_turn = state.turn_number
            else:
                yield from reduce_attack_action(action, state)


class SFA092FezandipitiEXFixed(PokemonCard):
    """Fezandipiti ex with accurate Cruel Arrow attack damage (not damage counters)."""

    def __init__(self) -> None:
        super().__init__()
        self.set_name = "SFA"
        self.number = "092"
        self.id = f"{self.set_name}-{self.number}"
        self.name = "Fezandipiti ex"
        self.hp = 210
        self.max_hp = 210
        self.pokemonType = PokemonType.EX
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.DARK
        self.retreat = [CardType.COLORLESS]
        self.weakness = [CardType.FIGHTING]
        self.resistance = []
        self.prize = 2

        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []

        self.attacks = [
            Attack(
                {
                    "name": "Cruel Arrow",
                    "damage": 100,
                    "cost": [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS],
                    "text": (
                        "This attack does 100 damage to 1 of your opponent's Pokémon. "
                        "(Don't apply Weakness and Resistance for Benched Pokémon.)"
                    ),
                }
            )
        ]

        self.abilityUsed = False
        self.ability = [
            ActiveAbility(
                {
                    "name": "Flip the Script",
                    "abilityType": AbilityType.ACTIVE_ABILITY,
                    "onceUsedPerTurn": True,
                    "text": (
                        "Once during your turn, if any of your Pokémon were Knocked Out during "
                        "your opponent's last turn, you may draw 3 cards. You can't use more "
                        "than 1 Flip the Script Ability each turn."
                    ),
                }
            )
        ]

    def get_actions(self, state):
        actions = []
        if self.position == PokemonPosition.ACTIVE:
            for attack in self.attacks:
                if check_energy(list(attack.cost), list(self.energy)):
                    for target in opponent_active(state):
                        actions.append(AttackAction(state.turn, self, attack, target))

        player = current_player(state)
        if (
            not self.abilityUsed
            and not player.onceUsedTurn.get("Flip the Script", False)
            and player.hasPokemonDead
            and len(player.left) > 0
        ):
            actions.append(UseAbilityAction(state.turn, self, self.ability[0]))

        return actions

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            reduce_play_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            player = current_player(state)
            opponent = opponent_player(state)
            candidates = opponent_all_pokemon(state)

            tips = "You used Cruel Arrow. Choose 1 of your opponent's Pokémon to deal 100 damage to."
            pick_actions = choose_card_actions(
                player.id, opponent.id, 1, 1, candidates, indexed=True, tips=tips, source=self
            )
            chosen = yield from reduce_choose_card_actions(pick_actions, state)
            target = chosen[0]
            was_active = target.position == PokemonPosition.ACTIVE

            arrow_attack = copy.copy(action.attack)
            arrow_attack.damage = 100
            arrow_action = AttackAction(state.turn, self, arrow_attack, target)
            yield from reduce_attack_damage(
                arrow_action, state, apply_weakness_resistance=was_active
            )
            next_turn(state)
        elif isinstance(action, UseAbilityAction):
            player = current_player(state)
            draw_cards = player.left[: min(3, len(player.left))]
            if draw_cards:
                move_cards(
                    draw_cards,
                    (player.id, CardPosition.LEFT),
                    (player.id, CardPosition.HAND),
                    state,
                )
            self.abilityUsed = True
            player.onceUsedTurn["Flip the Script"] = True


class SCR133CrispinFixed(SupporterCard):
    """Crispin with deterministic state.rng deck shuffling."""

    def __init__(self) -> None:
        super().__init__()
        self.set_name = "SCR"
        self.number = "133"
        self.id = f"{self.set_name}-{self.number}"
        self.name = "Crispin"
        self.cardType = CardType.NONE
        self.text = (
            "Search your deck for up to 2 Basic Energy cards of different types, reveal them, "
            "and put 1 of them into your hand. Attach the other to 1 of your Pokémon. "
            "Then, shuffle your deck."
        )

    def get_actions(self, state):
        if not current_player(state).supporterPlayedTurn:
            return [UseSupporterAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseSupporterAction):
            return
        player = current_player(state)
        player.supporterPlayedTurn = True

        move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)

        basic_energies = [
            card for card in player.left
            if card.superType == SuperType.ENERGY and card.energyType == EnergyType.BASIC
        ]
        if basic_energies:
            tips = "You used Crispin. Choose up to 1 Basic Energy card to put into your hand."
            hand_actions = choose_card_actions(
                player.id, player.id, 0, 1, basic_energies, tips=tips, source=self
            )
            chosen_hand = yield from reduce_choose_card_actions(hand_actions, state)
            if chosen_hand and chosen_hand[0] in player.left:
                first_energy = chosen_hand[0]
                move_cards(
                    first_energy,
                    (player.id, CardPosition.LEFT),
                    (player.id, CardPosition.HAND),
                    state,
                )
                other_types = [
                    card for card in player.left
                    if card.superType == SuperType.ENERGY
                    and card.energyType == EnergyType.BASIC
                    and card.cardType != first_energy.cardType
                ]
                my_pokemon = current_all_pokemon(state)
                if other_types and my_pokemon:
                    tips = (
                        "You used Crispin. Choose up to 1 Basic Energy card of a different "
                        "type to attach to 1 of your Pokémon."
                    )
                    attach_actions = choose_card_actions(
                        player.id, player.id, 0, 1, other_types, tips=tips, source=self
                    )
                    chosen_attach = yield from reduce_choose_card_actions(attach_actions, state)
                    if chosen_attach and chosen_attach[0] in player.left:
                        second_energy = chosen_attach[0]
                        tips = f"Choose 1 of your Pokémon to attach {second_energy.name} to."
                        tgt_actions = choose_card_actions(
                            player.id, player.id, 1, 1, my_pokemon, indexed=True, tips=tips, source=self
                        )
                        chosen_tgt = yield from reduce_choose_card_actions(tgt_actions, state)
                        if chosen_tgt:
                            target = chosen_tgt[0]
                            target.energy.extend(second_energy.provides)
                            target_pos = (
                                CardPosition.ACTIVE_ATTACHMENT
                                if target.cardPosition == CardPosition.ACTIVE
                                else CardPosition.BENCH_ATTACHMENT
                            )
                            move_cards(
                                second_energy,
                                (player.id, CardPosition.LEFT),
                                (player.id, target_pos, target.index),
                                state,
                            )
                            player.reward.apply_energy_attached_reward(1)

        shuffle_cards(player.left, state)


class TWM165UnfairStampFixed(ItemCard):
    """Unfair Stamp with deterministic state.rng deck shuffling for both players."""

    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TWM"
        self.number = "165"
        self.id = f"{self.set_name}-{self.number}"
        self.name = "Unfair Stamp"
        self.cardType = CardType.NONE
        self.is_ace_spec = True
        self.cardTag = CardTag.ACE_SPEC
        self.text = (
            "You can use this card only if any of your Pokémon were Knocked Out during your "
            "opponent's last turn. Each player shuffles their hand into their deck. "
            "Then, you draw 5 cards, and your opponent draws 2 cards."
        )

    def get_actions(self, state):
        if current_player(state).hasPokemonDead:
            return [UseItemAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseItemAction):
            return
        player = current_player(state)
        opponent = opponent_player(state)

        move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)

        if player.hand:
            move_cards(player.hand[:], (player.id, CardPosition.HAND), (player.id, CardPosition.LEFT), state)
        shuffle_cards(player.left, state)

        if opponent.hand:
            move_cards(opponent.hand[:], (opponent.id, CardPosition.HAND), (opponent.id, CardPosition.LEFT), state)
        shuffle_cards(opponent.left, state)

        p_draw = player.left[: min(5, len(player.left))]
        if p_draw:
            move_cards(p_draw, (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)

        o_draw = opponent.left[: min(2, len(opponent.left))]
        if o_draw:
            move_cards(o_draw, (opponent.id, CardPosition.LEFT), (opponent.id, CardPosition.HAND), state)


class TEF144BuddyBuddyPoffinFixed(ItemCard):
    """Buddy-Buddy Poffin enforcing firstTurnPlayed=True on benched Basics."""

    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TEF"
        self.number = "144"
        self.id = f"{self.set_name}-{self.number}"
        self.name = "Buddy-Buddy Poffin"
        self.cardType = CardType.NONE
        self.text = (
            "Search your deck for up to 2 Basic Pokémon with 70 HP or less and put them "
            "onto your Bench. Then, shuffle your deck."
        )

    def get_actions(self, state):
        player = current_player(state)
        if player.benchSize - len(player.bench) >= 1:
            return [UseItemAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseItemAction):
            return
        player = current_player(state)

        move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)

        cards = [
            card for card in player.left
            if card.superType == SuperType.POKEMON and card.stage == Stage.BASIC and card.hp <= 70
        ]
        bench_left = player.benchSize - len(player.bench)
        max_pick = min(len(cards), bench_left, 2)

        if max_pick > 0:
            tips = f"You used Buddy-Buddy Poffin. Choose up to {max_pick} Basic Pokémon (<=70 HP) to bench."
            actions = choose_card_actions(
                player.id, player.id, 0, max_pick, cards, tips=tips, source=self
            )
            chosen = yield from reduce_choose_card_actions(actions, state)
            if chosen:
                move_cards(
                    chosen,
                    (player.id, CardPosition.LEFT),
                    (player.id, CardPosition.BENCH),
                    state,
                )
                for mon in chosen:
                    mon.firstTurnPlayed = True

        shuffle_cards(player.left, state)
