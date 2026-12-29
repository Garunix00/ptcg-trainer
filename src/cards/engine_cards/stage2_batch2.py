from __future__ import annotations

import inspect

import ptcg.core.reducer as ptcg_reducer
import ptcg.utils.utils as ptcg_utils
from ptcg.core.ability import InstantAbility, PassiveAbility
from ptcg.core.action import (
    AttackAction,
    DiscardStadiumAction,
    PlayPokemonAction,
    PutStadiumAction,
    UseItemAction,
    UseSupporterAction,
    choose_card_actions,
)
from ptcg.core.attack import Attack
from ptcg.core.card import EnergyCard, ItemCard, PokemonCard, StadiumCard, SupporterCard
from ptcg.core.enums import (
    AbilityTrigger,
    AbilityType,
    CardPosition,
    CardType,
    Coin,
    EnergyType,
    PlayerId,
    PokemonPosition,
    PokemonRule,
    PokemonType,
    Stage,
    SuperType,
    TrainerType,
)
from ptcg.core.exceptions import GameTermination
from ptcg.core.reducer import (
    _force_active_replacement,
    reduce_attack_action,
    reduce_choose_card_actions,
)
from ptcg.utils.utils import (
    check_energy,
    current_all_pokemon,
    current_player,
    discard_card,
    flip_coin,
    next_turn,
    opponent_active,
    opponent_all_pokemon,
    opponent_bench,
    opponent_player,
    shuffle_cards,
)


def has_rule_box(card: PokemonCard) -> bool:
    """Return True for Pokemon with a Rule Box (ex, Mega ex, V, VSTAR, Radiant, etc.)."""
    if getattr(card, "pokemonType", PokemonType.NORMAL) != PokemonType.NORMAL:
        return True
    if getattr(card, "pokemonRule", PokemonRule.NONE) == PokemonRule.RADIANT:
        return True
    if getattr(card, "prize", 1) > 1:
        return True
    return False


class POR062MeowthEX(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "POR"
        self.number = "062"
        self.id = f"{self.set_name}-{self.number}"
        self.name = "Meowth ex"
        self.hp = 170
        self.max_hp = 170
        self.pokemonType = PokemonType.EX
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.COLORLESS
        self.retreat = [CardType.COLORLESS]
        self.weakness = [CardType.FIGHTING]
        self.resistance = []
        self.prize = 2

        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []

        self.ability = [
            InstantAbility(
                {
                    "name": "Last-Ditch Catch",
                    "abilityType": AbilityType.INSTANT_ABILITY,
                    "onceUsedPerTurn": True,
                    "text": (
                        "Once during your turn, when you play this Pokémon from your hand onto "
                        "your Bench, you may use this Ability. Search your deck for a Supporter "
                        "card, reveal it, and put it into your hand. Then, shuffle your deck. "
                        "You can't use more than 1 Ability that has \"Last-Ditch\" in its name each turn."
                    ),
                }
            )
        ]

        self.attacks = [
            Attack(
                {
                    "name": "Tuck Tail",
                    "damage": 60,
                    "cost": [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS],
                    "text": "Put this Pokémon and all attached cards into your hand.",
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

    def _last_ditch_used_this_turn(self, player) -> bool:
        return any(used for key, used in player.onceUsedTurn.items() if "last-ditch" in str(key).lower())

    def _last_ditch_catch(self, state):
        player = current_player(state)
        if self._last_ditch_used_this_turn(player):
            return

        supporters = [
            c
            for c in player.left
            if c.superType == SuperType.TRAINER and c.trainerType == TrainerType.SUPPORTER
        ]
        if not supporters:
            return

        tips = (
            "Meowth ex Last-Ditch Catch: You may choose 1 Supporter card from your deck "
            "to put into your hand (or choose 0 to decline)."
        )
        pick_actions = choose_card_actions(
            player.id, player.id, 0, 1, supporters, tips=tips, source=self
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
            player.onceUsedTurn["Last-Ditch Catch"] = True

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
            if action.position == PokemonPosition.BENCH:
                yield from self._last_ditch_catch(state)
        elif isinstance(action, AttackAction):
            player = current_player(state)
            yield from reduce_attack_action(action, state, auto_end_turn=False)

            if self in player.active:
                player.active.remove(self)
                returned = [self] + list(self.attachment)
                self.attachment = []
                self.energy = []
                self.position = None
                for orig in returned:
                    fresh = type(orig)()
                    fresh.cardPosition = CardPosition.HAND
                    player.hand.append(fresh)
                for idx, card in enumerate(player.hand, start=1):
                    card.index = idx

                if not player.bench:
                    raise GameTermination
                yield from _force_active_replacement(player, state, player.id)

            next_turn(state)


class DRI010Shaymin(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "010"
        self.id = f"{self.set_name}-{self.number}"
        self.name = "Shaymin"
        self.hp = 80
        self.max_hp = 80
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.GRASS
        self.retreat = [CardType.COLORLESS]
        self.weakness = [CardType.FIRE]
        self.resistance = []
        self.prize = 1

        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []

        self.ability = [
            PassiveAbility(
                {
                    "name": "Flower Curtain",
                    "abilityType": AbilityType.PASSIVE_ABILITY,
                    "abilityTrigger": AbilityTrigger.ATTACKED,
                    "onceUsedPerTurn": False,
                    "text": (
                        "Prevent all damage done to your Benched Pokémon that don't have a "
                        "Rule Box by attacks from your opponent's Pokémon."
                    ),
                }
            )
        ]

        self.attacks = [
            Attack(
                {
                    "name": "Smash Kick",
                    "damage": 30,
                    "cost": [CardType.COLORLESS, CardType.COLORLESS],
                    "text": "",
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
        if not isinstance(action, AttackAction):
            return
        if action.target in opponent_bench(state) and not has_rule_box(action.target):
            action.attack.damage = 0

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            yield from reduce_attack_action(action, state)


class POR084RosasEncouragement(SupporterCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "POR"
        self.number = "084"
        self.id = f"{self.set_name}-{self.number}"
        self.name = "Rosa's Encouragement"
        self.cardType = CardType.NONE
        self.text = (
            "You can use this card only if you have more Prize cards remaining than your opponent. "
            "Attach up to 2 Basic Energy cards from your discard pile to 1 of your Stage 2 Pokémon."
        )

    @staticmethod
    def _stage2_targets(state) -> list[PokemonCard]:
        return [m for m in current_all_pokemon(state) if m.stage == Stage.STAGE_2]

    @staticmethod
    def _discard_basic_energy(player) -> list[EnergyCard]:
        return [
            c
            for c in player.discard
            if c.superType == SuperType.ENERGY and c.energyType == EnergyType.BASIC
        ]

    def get_actions(self, state):
        player = current_player(state)
        opponent = opponent_player(state)
        if player.supporterPlayedTurn:
            return []
        if len(player.prize) <= len(opponent.prize):
            return []
        if not self._stage2_targets(state) or not self._discard_basic_energy(player):
            return []
        return [UseSupporterAction(state.turn, self)]

    def reduce_action(self, action, state):
        if not isinstance(action, UseSupporterAction):
            return
        player = current_player(state)
        player.supporterPlayedTurn = True

        ptcg_utils.move_cards(
            self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state
        )

        stage2_mons = self._stage2_targets(state)
        energies = self._discard_basic_energy(player)
        if not stage2_mons or not energies:
            return

        tgt_actions = choose_card_actions(
            player.id,
            player.id,
            1,
            1,
            stage2_mons,
            indexed=True,
            tips="Rosa's Encouragement: Choose 1 of your Stage 2 Pokémon.",
            source=self,
        )
        target = (yield from reduce_choose_card_actions(tgt_actions, state))[0]

        max_pick = min(2, len(energies))
        e_actions = choose_card_actions(
            player.id,
            player.id,
            1,
            max_pick,
            energies,
            indexed=True,
            tips=f"Rosa's Encouragement: Choose up to {max_pick} Basic Energy card(s) from your discard to attach to {target.name}.",
            source=self,
        )
        chosen_energies = yield from reduce_choose_card_actions(e_actions, state)

        target_pos = (
            CardPosition.ACTIVE_ATTACHMENT
            if target.cardPosition == CardPosition.ACTIVE
            else CardPosition.BENCH_ATTACHMENT
        )
        for energy_card in chosen_energies:
            if energy_card in player.discard:
                target.energy.extend(energy_card.provides)
                ptcg_utils.move_cards(
                    energy_card,
                    (player.id, CardPosition.DISCARD),
                    (player.id, target_pos, target.index),
                    state,
                )
                player.reward.apply_energy_attached_reward(1)


class POR076Judge(SupporterCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "POR"
        self.number = "076"
        self.id = f"{self.set_name}-{self.number}"
        self.name = "Judge"
        self.cardType = CardType.NONE
        self.text = "Each player shuffles their hand into their deck and draws 4 cards."

    def get_actions(self, state):
        if not current_player(state).supporterPlayedTurn:
            return [UseSupporterAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseSupporterAction):
            return
        player = current_player(state)
        opponent = opponent_player(state)
        player.supporterPlayedTurn = True

        ptcg_utils.move_cards(
            self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state
        )

        if player.hand:
            ptcg_utils.move_cards(
                player.hand[:], (player.id, CardPosition.HAND), (player.id, CardPosition.LEFT), state
            )
        shuffle_cards(player.left, state)

        if opponent.hand:
            ptcg_utils.move_cards(
                opponent.hand[:], (opponent.id, CardPosition.HAND), (opponent.id, CardPosition.LEFT), state
            )
        shuffle_cards(opponent.left, state)

        p_draw = player.left[: min(4, len(player.left))]
        if p_draw:
            ptcg_utils.move_cards(
                p_draw, (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state
            )

        o_draw = opponent.left[: min(4, len(opponent.left))]
        if o_draw:
            ptcg_utils.move_cards(
                o_draw, (opponent.id, CardPosition.LEFT), (opponent.id, CardPosition.HAND), state
            )


class POR081PokePad(ItemCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "POR"
        self.number = "081"
        self.id = f"{self.set_name}-{self.number}"
        self.name = "Pok\u00e9 Pad"
        self.cardType = CardType.NONE
        self.text = (
            "Search your deck for a Pokémon that doesn't have a Rule Box, reveal it, "
            "and put it into your hand. Then, shuffle your deck."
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
            if c.superType == SuperType.POKEMON and not has_rule_box(c)
        ]
        if candidates:
            tips = "Poké Pad: Choose up to 1 Pokémon without a Rule Box from your deck."
            pick_actions = choose_card_actions(
                player.id, player.id, 0, 1, candidates, tips=tips, source=self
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


class POR071CrushingHammer(ItemCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "POR"
        self.number = "071"
        self.id = f"{self.set_name}-{self.number}"
        self.name = "Crushing Hammer"
        self.cardType = CardType.NONE
        self.text = "Flip a coin. If heads, discard an Energy from 1 of your opponent's Pokémon."

    @staticmethod
    def _opp_pokemon_with_energy(state) -> list[PokemonCard]:
        return [
            mon
            for mon in opponent_all_pokemon(state)
            if any(isinstance(att, EnergyCard) for att in mon.attachment)
        ]

    def get_actions(self, state):
        if self._opp_pokemon_with_energy(state):
            return [UseItemAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseItemAction):
            return
        player = current_player(state)
        opponent = opponent_player(state)

        ptcg_utils.move_cards(
            self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state
        )

        if flip_coin(state) != Coin.HEAD:
            return

        targets = self._opp_pokemon_with_energy(state)
        if not targets:
            return

        mon_actions = choose_card_actions(
            player.id,
            opponent.id,
            1,
            1,
            targets,
            indexed=True,
            tips="Crushing Hammer (Heads): Choose 1 of your opponent's Pokémon to discard an Energy from.",
            source=self,
        )
        target_mon = (yield from reduce_choose_card_actions(mon_actions, state))[0]

        attached_energies = [att for att in target_mon.attachment if isinstance(att, EnergyCard)]
        if not attached_energies:
            return

        e_actions = choose_card_actions(
            player.id,
            opponent.id,
            1,
            1,
            attached_energies,
            indexed=True,
            tips=f"Crushing Hammer: Choose 1 Energy attached to {target_mon.name} to discard.",
            source=self,
        )
        chosen_energy = (yield from reduce_choose_card_actions(e_actions, state))[0]

        src_pos = (
            CardPosition.ACTIVE_ATTACHMENT
            if target_mon.cardPosition == CardPosition.ACTIVE
            else CardPosition.BENCH_ATTACHMENT
        )
        ptcg_utils.move_cards(
            chosen_energy,
            (opponent.id, src_pos, target_mon.index),
            (opponent.id, CardPosition.DISCARD),
            state,
        )
        for etype in chosen_energy.provides:
            if etype in target_mon.energy:
                target_mon.energy.remove(etype)


class MEG127RiskyRuins(StadiumCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "MEG"
        self.number = "127"
        self.id = f"{self.set_name}-{self.number}"
        self.name = "Risky Ruins"
        self.cardType = CardType.NONE
        self.text = (
            "Whenever any player puts a Basic non-{D} Pokémon onto their Bench during "
            "their turn, place 2 damage counters on that Pokémon."
        )
        self.playedFrom = None

    def get_actions(self, state):
        player = current_player(state)
        if (
            not player.stadiumPlayedTurn
            and self in player.hand
            and not any(s.name == self.name for s in state.stadium)
        ):
            return [PutStadiumAction(player.id, self)]
        return []

    def on_pokemon_benched(self, pokemon: PokemonCard, state) -> None:
        player = current_player(state)
        if (
            pokemon in player.bench
            and pokemon.stage == Stage.BASIC
            and pokemon.cardType != CardType.DARK
        ):
            pokemon.hp = max(0, pokemon.hp - 20)
            state.auto_events.append(f"Risky Ruins placed 2 damage counters on {pokemon.name}.")

    def reduce_action(self, action, state):
        player = current_player(state)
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
        elif isinstance(action, DiscardStadiumAction):
            if self in state.stadium:
                state.stadium.remove(self)
            owner = (
                state.player1
                if self.playedFrom == PlayerId.PLAYER1
                else state.player2
                if self.playedFrom == PlayerId.PLAYER2
                else player
            )
            discard_card(owner, self)
