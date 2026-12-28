from __future__ import annotations

import inspect

import ptcg.core.reducer as ptcg_reducer
import ptcg.utils.utils as ptcg_utils
from ptcg.core.ability import ActiveAbility, InstantAbility
from ptcg.core.action import (
    AttackAction,
    DiscardStadiumAction,
    EvolvePokemonAction,
    PlayPokemonAction,
    PutStadiumAction,
    UseAbilityAction,
    UseItemAction,
    UseSupporterAction,
    UseToolAction,
    choose_card_actions,
)
from ptcg.core.attack import Attack
from ptcg.core.card import (
    EnergyCard,
    ItemCard,
    PokemonCard,
    StadiumCard,
    SupporterCard,
    ToolCard,
)
from ptcg.core.enums import (
    AbilityType,
    CardPosition,
    CardType,
    EnergyType,
    PlayerId,
    PokemonPosition,
    PokemonRule,
    PokemonType,
    Stage,
    SuperType,
)
from ptcg.core.reducer import (
    _handle_knockout,
    reduce_attack_action,
    reduce_attack_damage,
    reduce_choose_card_actions,
    reduce_recoil_damage,
)
from ptcg.utils.utils import (
    can_attach_tool,
    check_energy,
    current_all_pokemon,
    current_bench,
    current_player,
    discard_card,
    opponent_active,
    opponent_player,
    shuffle_cards,
)


def pokemon_max_hp(pokemon: PokemonCard) -> int:
    return int(getattr(pokemon, "max_hp", type(pokemon)().hp))


def _is_attack_locked(pokemon: PokemonCard, attack_name: str, state) -> bool:
    return (
        getattr(pokemon, "_locked_attack_name", None) == attack_name
        and getattr(pokemon, "_locked_attack_turn", None) == state.turn_number
    )


def _set_attack_lock(pokemon: PokemonCard, attack_name: str, state) -> None:
    # Called immediately after next_turn(state), when state.turn_number is the opponent's turn.
    # The player's very next turn will be state.turn_number + 1.
    pokemon._locked_attack_name = attack_name
    pokemon._locked_attack_turn = state.turn_number + 1


class ASC112Riolu(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "ASC"
        self.number = "112"
        self.id = f"{self.set_name}-{self.number}"
        self.name = "Riolu"
        self.hp = 80
        self.max_hp = 80
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.FIGHTING
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.PSYCHIC]
        self.resistance = []
        self.prize = 1

        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self._locked_attack_name: str | None = None
        self._locked_attack_turn: int | None = None

        self.attacks = [
            Attack(
                {
                    "name": "Accelerating Stab",
                    "damage": 30,
                    "cost": [CardType.FIGHTING],
                    "text": "During your next turn, this Pokemon can't use Accelerating Stab.",
                }
            )
        ]

    def get_actions(self, state):
        actions = []
        if self.position == PokemonPosition.ACTIVE:
            for attack in self.attacks:
                if _is_attack_locked(self, attack.name, state):
                    continue
                if check_energy(list(attack.cost), list(self.energy)):
                    for target in opponent_active(state):
                        actions.append(AttackAction(state.turn, self, attack, target))
        return actions

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            player = current_player(state)
            yield from reduce_attack_action(action, state, auto_end_turn=False)
            ptcg_utils.next_turn(state)
            if self in player.active:
                _set_attack_lock(self, "Accelerating Stab", state)


class MEG077MegaLucarioEX(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "MEG"
        self.number = "077"
        self.id = f"{self.set_name}-{self.number}"
        self.name = "Mega Lucario ex"
        self.hp = 340
        self.max_hp = 340
        self.pokemonType = PokemonType.EX
        self.pokemonRule = PokemonRule.NONE
        self.is_mega_ex = True
        self.stage = Stage.STAGE_1
        self.cardType = CardType.FIGHTING
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.PSYCHIC]
        self.resistance = []
        self.prize = 3

        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Riolu"]
        self.evolved = []
        self._locked_attack_name: str | None = None
        self._locked_attack_turn: int | None = None

        self.attacks = [
            Attack(
                {
                    "name": "Aura Jab",
                    "damage": 130,
                    "cost": [CardType.FIGHTING],
                    "text": (
                        "Attach up to 3 Basic {F} Energy cards from your discard pile "
                        "to your Benched Pokemon in any way you like."
                    ),
                }
            ),
            Attack(
                {
                    "name": "Mega Brave",
                    "damage": 270,
                    "cost": [CardType.FIGHTING, CardType.FIGHTING],
                    "text": "During your next turn, this Pokemon can't use Mega Brave.",
                }
            ),
        ]

    def get_actions(self, state):
        actions = []
        if self.position == PokemonPosition.ACTIVE:
            for attack in self.attacks:
                if _is_attack_locked(self, attack.name, state):
                    continue
                if check_energy(list(attack.cost), list(self.energy)):
                    for target in opponent_active(state):
                        actions.append(AttackAction(state.turn, self, attack, target))
        return actions

    def reduce_action(self, action, state):
        if isinstance(action, EvolvePokemonAction):
            ptcg_reducer.reduce_evolve_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            player = current_player(state)
            if action.attack.name == "Aura Jab":
                yield from reduce_attack_action(action, state, auto_end_turn=False)
                fighting_discard = [
                    c
                    for c in player.discard
                    if c.superType == SuperType.ENERGY
                    and c.energyType == EnergyType.BASIC
                    and c.cardType == CardType.FIGHTING
                ]
                if fighting_discard and player.bench:
                    max_pick = min(3, len(fighting_discard))
                    e_actions = choose_card_actions(
                        player.id,
                        player.id,
                        0,
                        max_pick,
                        fighting_discard,
                        indexed=True,
                        tips=f"Aura Jab: Choose up to {max_pick} Basic Fighting Energy from discard to attach to Benched Pokemon.",
                        source=self,
                    )
                    chosen_energies = yield from reduce_choose_card_actions(e_actions, state)
                    for energy_card in chosen_energies:
                        if energy_card not in player.discard or not player.bench:
                            continue
                        tgt_actions = choose_card_actions(
                            player.id,
                            player.id,
                            1,
                            1,
                            player.bench,
                            indexed=True,
                            tips=f"Aura Jab: Choose a Benched Pokemon to attach {energy_card.name} to.",
                            source=self,
                        )
                        target = (yield from reduce_choose_card_actions(tgt_actions, state))[0]
                        target.energy.extend(energy_card.provides)
                        ptcg_utils.move_cards(
                            energy_card,
                            (player.id, CardPosition.DISCARD),
                            (player.id, CardPosition.BENCH_ATTACHMENT, target.index),
                            state,
                        )
                        player.reward.apply_energy_attached_reward(1)
                ptcg_utils.next_turn(state)
            else:
                yield from reduce_attack_action(action, state, auto_end_turn=False)
                ptcg_utils.next_turn(state)
                if self in player.active:
                    _set_attack_lock(self, "Mega Brave", state)


class MEG072Makuhita(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "MEG"
        self.number = "072"
        self.id = f"{self.set_name}-{self.number}"
        self.name = "Makuhita"
        self.hp = 80
        self.max_hp = 80
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.FIGHTING
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.PSYCHIC]
        self.resistance = []
        self.prize = 1

        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []

        self.attacks = [
            Attack({"name": "Corkscrew Punch", "damage": 10, "cost": [CardType.FIGHTING], "text": ""}),
            Attack(
                {
                    "name": "Confront",
                    "damage": 30,
                    "cost": [CardType.FIGHTING, CardType.FIGHTING],
                    "text": "",
                }
            ),
        ]

    def get_actions(self, state):
        actions = []
        if self.position == PokemonPosition.ACTIVE:
            for attack in self.attacks:
                if check_energy(list(attack.cost), list(self.energy)):
                    for target in opponent_active(state):
                        actions.append(AttackAction(state.turn, self, attack, target))
        return actions

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            yield from reduce_attack_action(action, state)


class MEG073Hariyama(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "MEG"
        self.number = "073"
        self.id = f"{self.set_name}-{self.number}"
        self.name = "Hariyama"
        self.hp = 150
        self.max_hp = 150
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.STAGE_1
        self.cardType = CardType.FIGHTING
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.PSYCHIC]
        self.resistance = []
        self.prize = 1

        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Makuhita"]
        self.evolved = []

        self.ability = [
            InstantAbility(
                {
                    "name": "Heave-Ho Catcher",
                    "abilityType": AbilityType.INSTANT_ABILITY,
                    "onceUsedPerTurn": False,
                    "text": (
                        "Once during your turn, when you play this Pokemon from your hand to "
                        "evolve 1 of your Pokemon, you may switch in 1 of your opponent's "
                        "Benched Pokemon to the Active Spot."
                    ),
                }
            )
        ]

        self.attacks = [
            Attack(
                {
                    "name": "Wild Press",
                    "damage": 210,
                    "cost": [CardType.FIGHTING, CardType.FIGHTING, CardType.FIGHTING],
                    "text": "This Pokemon also does 70 damage to itself.",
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

    def reduce_action(self, action, state):
        if isinstance(action, EvolvePokemonAction):
            ptcg_reducer.reduce_evolve_pokemon_action(action, state)
            player = current_player(state)
            opponent = opponent_player(state)
            if opponent.bench and opponent.active:
                gust_actions = choose_card_actions(
                    player.id,
                    opponent.id,
                    0,
                    1,
                    opponent.bench,
                    indexed=True,
                    tips="Heave-Ho Catcher: You may choose 1 opponent Benched Pokemon to switch to Active.",
                    source=self,
                )
                chosen = yield from reduce_choose_card_actions(gust_actions, state)
                if chosen and chosen[0] in opponent.bench:
                    ptcg_utils.switch_pokemon(chosen[0], opponent.active[0], opponent)
        elif isinstance(action, AttackAction):
            player = current_player(state)
            yield from reduce_attack_action(action, state, auto_end_turn=False)
            if self in player.active:
                yield from reduce_recoil_damage(self, 70, state)
            ptcg_utils.next_turn(state)


class MEG075Solrock(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "MEG"
        self.number = "075"
        self.id = f"{self.set_name}-{self.number}"
        self.name = "Solrock"
        self.hp = 110
        self.max_hp = 110
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.FIGHTING
        self.retreat = [CardType.COLORLESS]
        self.weakness = [CardType.GRASS]
        self.resistance = []
        self.prize = 1

        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []

        self.attacks = [
            Attack(
                {
                    "name": "Cosmic Beam",
                    "damage": 70,
                    "cost": [CardType.FIGHTING],
                    "text": (
                        "If you don't have Lunatone on your Bench, this attack does nothing. "
                        "This attack's damage isn't affected by Weakness or Resistance."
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
        return actions

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            has_bench_lunatone = any(m.name == "Lunatone" for m in current_bench(state))
            if has_bench_lunatone:
                yield from reduce_attack_damage(action, state, apply_weakness_resistance=False)
            ptcg_utils.next_turn(state)


class MEG074Lunatone(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "MEG"
        self.number = "074"
        self.id = f"{self.set_name}-{self.number}"
        self.name = "Lunatone"
        self.hp = 110
        self.max_hp = 110
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.FIGHTING
        self.retreat = [CardType.COLORLESS]
        self.weakness = [CardType.GRASS]
        self.resistance = []
        self.prize = 1

        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []

        self.abilityUsed = False
        self.ability = [
            ActiveAbility(
                {
                    "name": "Lunar Cycle",
                    "abilityType": AbilityType.ACTIVE_ABILITY,
                    "onceUsedPerTurn": True,
                    "text": (
                        "Once during your turn, if you have Solrock in play, you may discard "
                        "a Basic {F} Energy card from your hand in order to use this Ability. "
                        "Draw 3 cards. You can't use more than 1 Lunar Cycle Ability each turn."
                    ),
                }
            )
        ]

        self.attacks = [
            Attack(
                {
                    "name": "Power Gem",
                    "damage": 50,
                    "cost": [CardType.FIGHTING, CardType.FIGHTING],
                    "text": "",
                }
            )
        ]

    @staticmethod
    def _basic_fighting_in_hand(player) -> list[EnergyCard]:
        return [
            c
            for c in player.hand
            if c.superType == SuperType.ENERGY
            and c.energyType == EnergyType.BASIC
            and c.cardType == CardType.FIGHTING
        ]

    def get_actions(self, state):
        actions = []
        player = current_player(state)
        if self.position == PokemonPosition.ACTIVE:
            for attack in self.attacks:
                if check_energy(list(attack.cost), list(self.energy)):
                    for target in opponent_active(state):
                        actions.append(AttackAction(state.turn, self, attack, target))

        has_solrock = any(m.name == "Solrock" for m in current_all_pokemon(state))
        if (
            not self.abilityUsed
            and not player.onceUsedTurn.get("Lunar Cycle", False)
            and has_solrock
            and self._basic_fighting_in_hand(player)
            and len(player.left) > 0
        ):
            actions.append(UseAbilityAction(state.turn, self, self.ability[0]))

        return actions

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            yield from reduce_attack_action(action, state)
        elif isinstance(action, UseAbilityAction):
            player = current_player(state)
            energies = self._basic_fighting_in_hand(player)
            if not energies:
                return
            pick_actions = choose_card_actions(
                player.id,
                player.id,
                1,
                1,
                energies,
                indexed=True,
                tips="Lunar Cycle: Choose 1 Basic Fighting Energy from your hand to discard.",
                source=self,
            )
            chosen = yield from reduce_choose_card_actions(pick_actions, state)
            if chosen and chosen[0] in player.hand:
                ptcg_utils.move_cards(
                    chosen[0],
                    (player.id, CardPosition.HAND),
                    (player.id, CardPosition.DISCARD),
                    state,
                )
                draw_cards = player.left[: min(3, len(player.left))]
                if draw_cards:
                    ptcg_utils.move_cards(
                        draw_cards,
                        (player.id, CardPosition.LEFT),
                        (player.id, CardPosition.HAND),
                        state,
                    )
            self.abilityUsed = True
            player.onceUsedTurn["Lunar Cycle"] = True


class MEG132WallysCompassion(SupporterCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "MEG"
        self.number = "132"
        self.id = f"{self.set_name}-{self.number}"
        self.name = "Wally's Compassion"
        self.cardType = CardType.NONE
        self.text = (
            "Heal all damage from 1 of your Mega Evolution Pokemon ex. "
            "If you healed any damage in this way, put all Energy attached to that Pokemon into your hand."
        )

    @staticmethod
    def _damaged_mega_targets(state) -> list[PokemonCard]:
        return [
            m
            for m in current_all_pokemon(state)
            if getattr(m, "is_mega_ex", False) and m.hp < pokemon_max_hp(m)
        ]

    def get_actions(self, state):
        player = current_player(state)
        if player.supporterPlayedTurn:
            return []
        if self._damaged_mega_targets(state):
            return [UseSupporterAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseSupporterAction):
            return
        player = current_player(state)
        player.supporterPlayedTurn = True
        ptcg_utils.move_cards(
            self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state
        )

        targets = self._damaged_mega_targets(state)
        if not targets:
            return

        pick_actions = choose_card_actions(
            player.id,
            player.id,
            1,
            1,
            targets,
            indexed=True,
            tips="Wally's Compassion: Choose 1 damaged Mega Evolution Pokemon ex to heal.",
            source=self,
        )
        target = (yield from reduce_choose_card_actions(pick_actions, state))[0]
        max_hp = pokemon_max_hp(target)
        if target.hp < max_hp:
            target.hp = max_hp
            attached_energies = [c for c in list(target.attachment) if isinstance(c, EnergyCard)]
            src_pos = (
                CardPosition.ACTIVE_ATTACHMENT
                if target.cardPosition == CardPosition.ACTIVE
                else CardPosition.BENCH_ATTACHMENT
            )
            for e_card in attached_energies:
                ptcg_utils.move_cards(
                    e_card,
                    (player.id, src_pos, target.index),
                    (player.id, CardPosition.HAND),
                    state,
                )
            target.energy.clear()


class MEG116FightingGong(ItemCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "MEG"
        self.number = "116"
        self.id = f"{self.set_name}-{self.number}"
        self.name = "Fighting Gong"
        self.cardType = CardType.NONE
        self.text = (
            "Search your deck for a Basic {F} Energy card or a Basic {F} Pokemon, "
            "reveal it, and put it into your hand. Then, shuffle your deck."
        )

    def get_actions(self, state):
        if len(current_player(state).left) > 0:
            return [UseItemAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseItemAction):
            return
        player = current_player(state)
        ptcg_utils.move_cards(
            self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state
        )

        candidates = [
            c
            for c in player.left
            if (
                c.superType == SuperType.ENERGY
                and c.energyType == EnergyType.BASIC
                and c.cardType == CardType.FIGHTING
            )
            or (
                c.superType == SuperType.POKEMON
                and c.stage == Stage.BASIC
                and c.cardType == CardType.FIGHTING
            )
        ]
        if candidates:
            pick_actions = choose_card_actions(
                player.id,
                player.id,
                0,
                1,
                candidates,
                tips="Fighting Gong: Choose up to 1 Basic Fighting Pokemon or Basic Fighting Energy.",
                source=self,
            )
            chosen = yield from reduce_choose_card_actions(pick_actions, state)
            if chosen and chosen[0] in player.left:
                ptcg_utils.move_cards(
                    chosen[0],
                    (player.id, CardPosition.LEFT),
                    (player.id, CardPosition.HAND),
                    state,
                )

        shuffle_cards(player.left, state)


class MEG124PremiumPowerPro(ItemCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "MEG"
        self.number = "124"
        self.id = f"{self.set_name}-{self.number}"
        self.name = "Premium Power Pro"
        self.cardType = CardType.NONE
        self.text = (
            "During this turn, attacks used by your {F} Pokemon do 30 more damage to "
            "your opponent's Active Pokemon (before applying Weakness and Resistance)."
        )

    def get_actions(self, state):
        return [UseItemAction(state.turn, self)]

    def reduce_action(self, action, state):
        if not isinstance(action, UseItemAction):
            return
        player = current_player(state)
        ptcg_utils.move_cards(
            self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state
        )
        player.fighting_damage_bonus = int(getattr(player, "fighting_damage_bonus", 0)) + 30


class ASC181AirBalloon(ToolCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "ASC"
        self.number = "181"
        self.id = f"{self.set_name}-{self.number}"
        self.name = "Air Balloon"
        self.cardType = CardType.NONE
        self.retreat_reduction = 2
        self.hasAttached = False
        self.attachedTo = None
        self.text = "The Retreat Cost of the Pokemon this card is attached to is {C}{C} less."

    def get_actions(self, state):
        if self.hasAttached:
            return []
        return [
            UseToolAction(state.turn, self, mon)
            for mon in current_all_pokemon(state)
            if can_attach_tool(mon)
        ]

    def reduce_action(self, action, state):
        if not isinstance(action, UseToolAction):
            return
        player = current_player(state)
        target = action.target
        target_pos = (
            CardPosition.ACTIVE_ATTACHMENT
            if target.cardPosition == CardPosition.ACTIVE
            else CardPosition.BENCH_ATTACHMENT
        )
        ptcg_utils.move_cards(
            self,
            (player.id, CardPosition.HAND),
            (player.id, target_pos, target.index),
            state,
        )
        self.hasAttached = True
        self.attachedTo = [target]


def apply_gravity_mountain_to_pokemon(pokemon: PokemonCard) -> None:
    if pokemon.stage == Stage.STAGE_2 and not getattr(pokemon, "_gravity_mountain_applied", False):
        pokemon.max_hp = pokemon_max_hp(pokemon) - 30
        pokemon.hp -= 30
        pokemon._gravity_mountain_applied = True


def remove_gravity_mountain_from_pokemon(pokemon: PokemonCard) -> None:
    if getattr(pokemon, "_gravity_mountain_applied", False):
        pokemon.max_hp = pokemon_max_hp(pokemon) + 30
        pokemon.hp += 30
        pokemon._gravity_mountain_applied = False


class SSP177GravityMountain(StadiumCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "SSP"
        self.number = "177"
        self.id = f"{self.set_name}-{self.number}"
        self.name = "Gravity Mountain"
        self.cardType = CardType.NONE
        self.reduces_stage2_hp = 30
        self.playedFrom = None
        self.text = "Each Stage 2 Pokemon in play (both yours and your opponent's) gets -30 HP."

    def get_actions(self, state):
        player = current_player(state)
        if (
            not player.stadiumPlayedTurn
            and self in player.hand
            and not any(s.name == self.name for s in state.stadium)
        ):
            return [PutStadiumAction(player.id, self)]
        return []

    def reduce_action(self, action, state):
        player = current_player(state)
        opponent = opponent_player(state)

        if isinstance(action, PutStadiumAction):
            if state.stadium:
                old_stadium = state.stadium[0]
                res = old_stadium.reduce_action(
                    DiscardStadiumAction(old_stadium.playedFrom, old_stadium), state
                )
                if inspect.isgenerator(res):
                    yield from res

            self.playedFrom = player.id
            player.stadiumPlayedTurn = True
            ptcg_utils.move_cards(
                self, (player.id, CardPosition.HAND), (None, CardPosition.STADIUM), state
            )

            # Reduce HP of every Stage 2 Pokemon in play by 30
            for mon in list(opponent.bench) + list(opponent.active) + list(player.bench) + list(player.active):
                apply_gravity_mountain_to_pokemon(mon)

            # Resolve any immediate KOs caused by max HP dropping <= current damage
            for mon in [m for m in list(opponent.bench) if m.hp <= 0]:
                if mon in opponent.bench:
                    yield from _handle_knockout(mon, player, opponent, state)
            for mon in [m for m in list(opponent.active) if m.hp <= 0]:
                if mon in opponent.active:
                    yield from _handle_knockout(mon, player, opponent, state)

            for mon in [m for m in list(player.bench) if m.hp <= 0]:
                if mon in player.bench:
                    saved_turn = state.turn
                    state.turn = opponent.id
                    try:
                        yield from _handle_knockout(mon, opponent, player, state)
                    finally:
                        state.turn = saved_turn
            for mon in [m for m in list(player.active) if m.hp <= 0]:
                if mon in player.active:
                    saved_turn = state.turn
                    state.turn = opponent.id
                    try:
                        yield from _handle_knockout(mon, opponent, player, state)
                    finally:
                        state.turn = saved_turn

        elif isinstance(action, DiscardStadiumAction):
            if self in state.stadium:
                state.stadium.remove(self)
            for mon in (
                list(state.player1.active)
                + list(state.player1.bench)
                + list(state.player2.active)
                + list(state.player2.bench)
            ):
                remove_gravity_mountain_from_pokemon(mon)
            owner = (
                state.player1
                if self.playedFrom == PlayerId.PLAYER1
                else state.player2
                if self.playedFrom == PlayerId.PLAYER2
                else player
            )
            discard_card(owner, self)
