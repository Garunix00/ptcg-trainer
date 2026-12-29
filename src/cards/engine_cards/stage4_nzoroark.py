from __future__ import annotations

import inspect

import ptcg.core.reducer as ptcg_reducer
import ptcg.utils.utils as ptcg_utils
from ptcg.core.ability import ActiveAbility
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
    Card,
    EnergyCard,
    ItemCard,
    PokemonCard,
    StadiumCard,
    SupporterCard,
    ToolCard,
    TrainerCard,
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
    SpecialCondition,
    Stage,
    SuperType,
)
from ptcg.core.reducer import (
    _handle_knockout,
    reduce_attack_action,
    reduce_attack_damage,
    reduce_choose_card_actions,
)
from ptcg.utils.utils import (
    can_attach_tool,
    check_energy,
    current_all_pokemon,
    current_player,
    discard_card,
    opponent_active,
    opponent_player,
    shuffle_cards,
)
from src.cards.engine_cards.stage2_batch3 import pokemon_max_hp


def is_ns_pokemon(card: object) -> bool:
    return isinstance(card, PokemonCard) and str(getattr(card, "name", "")).startswith("N's ")


def _is_all_attacks_locked(pokemon: PokemonCard, state) -> bool:
    return getattr(pokemon, "_all_attacks_locked_turn", None) == state.turn_number


def _set_all_attacks_lock(pokemon: PokemonCard, state) -> None:
    # Called right after next_turn(state), so player's next turn is state.turn_number + 1
    pokemon._all_attacks_locked_turn = state.turn_number + 1


class _NightJokerAttackChoice(Card):
    """Virtual choice token representing a Benched N's Pokemon attack for Night Joker."""

    def __init__(self, source_mon: PokemonCard, attack: Attack) -> None:
        super().__init__()
        self.source_mon = source_mon
        self.copied_attack = attack
        self.id = f"NJ-{source_mon.id}-{attack.name}"
        self.name = f"{source_mon.name}: {attack.name} ({attack.damage} dmg)"

    def get_actions(self, state):
        return []

    def reduce_action(self, action, state):
        return None


def _execute_ns_attack(attacker: PokemonCard, attack: Attack, target: PokemonCard, state):
    """Shared executor for N's Pokemon attacks (works natively AND when copied by Night Joker)."""
    player = current_player(state)
    opponent = opponent_player(state)
    atk_name = attack.name

    if atk_name == "Back Draft":
        basic_e = sum(
            1
            for c in opponent.discard
            if c.superType == SuperType.ENERGY and c.energyType == EnergyType.BASIC
        )
        dyn_atk = Attack({
            "name": atk_name,
            "damage": 30 * basic_e,
            "cost": list(attack.cost),
            "text": attack.text,
        })
        yield from reduce_attack_action(AttackAction(state.turn, attacker, dyn_atk, target), state)
        return

    if atk_name == "Flamebody Cannon":
        yield from reduce_attack_action(AttackAction(state.turn, attacker, attack, target), state, auto_end_turn=False)
        # Discard all Energy from attacker
        attached_e = [c for c in list(attacker.attachment) if isinstance(c, EnergyCard)]
        src_pos = (
            CardPosition.ACTIVE_ATTACHMENT
            if attacker.cardPosition == CardPosition.ACTIVE
            else CardPosition.BENCH_ATTACHMENT
        )
        for e_card in attached_e:
            ptcg_utils.move_cards(
                e_card,
                (player.id, src_pos, attacker.index),
                (player.id, CardPosition.DISCARD),
                state,
            )
        attacker.energy.clear()
        # 90 damage to 1 of opponent's Benched Pokemon (no Weakness/Resistance)
        if opponent.bench:
            b_spec = choose_card_actions(
                player.id,
                opponent.id,
                1,
                1,
                opponent.bench,
                indexed=True,
                tips="Flamebody Cannon: Choose 1 of your opponent's Benched Pokemon to deal 90 damage to.",
                source=attacker,
            )
            b_target = (yield from reduce_choose_card_actions(b_spec, state))[0]
            if b_target in opponent.bench:
                b_target.hp -= 90
                if b_target.hp <= 0:
                    yield from _handle_knockout(b_target, player, opponent, state)
        ptcg_utils.next_turn(state)
        return

    if atk_name == "Powerful Rage":
        dmg_counters = max(0, (pokemon_max_hp(attacker) - int(attacker.hp)) // 10)
        dyn_atk = Attack({
            "name": atk_name,
            "damage": 20 * dmg_counters,
            "cost": list(attack.cost),
            "text": attack.text,
        })
        yield from reduce_attack_action(AttackAction(state.turn, attacker, dyn_atk, target), state)
        return

    if atk_name == "Rampaging Thunder":
        yield from reduce_attack_action(AttackAction(state.turn, attacker, attack, target), state, auto_end_turn=False)
        ptcg_utils.next_turn(state)
        if attacker in player.active:
            _set_all_attacks_lock(attacker, state)
        return

    # Default: Shred, Virtuous Flame, Scratch, Rolling Tackle, Flare
    yield from reduce_attack_action(AttackAction(state.turn, attacker, attack, target), state)


class JTG097NsZorua(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "JTG"
        self.number = "097"
        self.id = "JTG-097"
        self.name = "N's Zorua"
        self.hp = 70
        self.max_hp = 70
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.DARK
        self.retreat = [CardType.COLORLESS]
        self.weakness = [CardType.GRASS]
        self.resistance = []
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.attacks = [
            Attack({"name": "Scratch", "damage": 20, "cost": [CardType.DARK], "text": ""})
        ]

    def get_actions(self, state):
        if self.position != PokemonPosition.ACTIVE or _is_all_attacks_locked(self, state):
            return []
        actions = []
        for attack in self.attacks:
            if check_energy(list(attack.cost), list(self.energy)):
                for target in opponent_active(state):
                    actions.append(AttackAction(state.turn, self, attack, target))
        return actions

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            yield from _execute_ns_attack(self, action.attack, action.target, state)


class JTG098NsZoroarkEX(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "JTG"
        self.number = "098"
        self.id = "JTG-098"
        self.name = "N's Zoroark ex"
        self.hp = 280
        self.max_hp = 280
        self.pokemonType = PokemonType.EX
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.STAGE_1
        self.cardType = CardType.DARK
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.GRASS]
        self.resistance = []
        self.prize = 2
        self.energy = []
        self.attachment = []
        self.evolveFrom = ["N's Zorua"]
        self.evolved = []
        self.abilityUsed = False
        self.ability = [
            ActiveAbility(
                {
                    "name": "Trade",
                    "abilityType": AbilityType.ACTIVE_ABILITY,
                    "onceUsedPerTurn": True,
                    "text": "You must discard a card from your hand in order to use this Ability. Once during your turn, you may draw 2 cards.",
                }
            )
        ]
        self.attacks = [
            Attack(
                {
                    "name": "Night Joker",
                    "damage": 0,
                    "cost": [CardType.DARK, CardType.DARK],
                    "text": "Choose 1 of your Benched N's Pokemon's attacks and use it as this attack.",
                }
            )
        ]

    @staticmethod
    def _benched_ns_attacks(player) -> list[_NightJokerAttackChoice]:
        options: list[_NightJokerAttackChoice] = []
        for mon in player.bench:
            if not is_ns_pokemon(mon):
                continue
            for atk in getattr(mon, "attacks", []):
                if atk.name == "Night Joker":
                    continue
                options.append(_NightJokerAttackChoice(mon, atk))
        return options

    def get_actions(self, state):
        actions = []
        player = current_player(state)
        if (
            self.position == PokemonPosition.ACTIVE
            and not _is_all_attacks_locked(self, state)
            and self._benched_ns_attacks(player)
        ):
            for attack in self.attacks:
                if check_energy(list(attack.cost), list(self.energy)):
                    for target in opponent_active(state):
                        actions.append(AttackAction(state.turn, self, attack, target))

        if not self.abilityUsed and len(player.hand) > 0 and len(player.left) > 0:
            actions.append(UseAbilityAction(state.turn, self, self.ability[0]))
        return actions

    def reduce_action(self, action, state):
        if isinstance(action, EvolvePokemonAction):
            ptcg_reducer.reduce_evolve_pokemon_action(action, state)
        elif isinstance(action, UseAbilityAction):
            player = current_player(state)
            if not player.hand:
                return
            pick_spec = choose_card_actions(
                player.id,
                player.id,
                1,
                1,
                player.hand,
                indexed=True,
                tips="Trade: Choose 1 card from your hand to discard, then draw 2 cards.",
                source=self,
            )
            chosen = yield from reduce_choose_card_actions(pick_spec, state)
            if chosen and chosen[0] in player.hand:
                ptcg_utils.move_cards(
                    chosen[0],
                    (player.id, CardPosition.HAND),
                    (player.id, CardPosition.DISCARD),
                    state,
                )
                draw_n = min(2, len(player.left))
                if draw_n > 0:
                    ptcg_utils.move_cards(
                        player.left[:draw_n],
                        (player.id, CardPosition.LEFT),
                        (player.id, CardPosition.HAND),
                        state,
                    )
            self.abilityUsed = True
        elif isinstance(action, AttackAction):
            player = current_player(state)
            options = self._benched_ns_attacks(player)
            if not options:
                ptcg_utils.next_turn(state)
                return
            if len(options) == 1:
                picked = options[0]
            else:
                atk_spec = choose_card_actions(
                    player.id,
                    player.id,
                    1,
                    1,
                    options,
                    indexed=False,
                    tips="Night Joker: Choose 1 of your Benched N's Pokemon's attacks to use.",
                    source=self,
                )
                picked = (yield from reduce_choose_card_actions(atk_spec, state))[0]
            yield from _execute_ns_attack(self, picked.copied_attack, action.target, state)


class ASC155NsZekrom(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "ASC"
        self.number = "155"
        self.id = "ASC-155"
        self.name = "N's Zekrom"
        self.hp = 130
        self.max_hp = 130
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.DRAGON
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = []
        self.resistance = []
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.attacks = [
            Attack({"name": "Shred", "damage": 70, "cost": [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS], "text": "This attack's damage isn't affected by any effects on your opponent's Active Pokemon."}),
            Attack({"name": "Rampaging Thunder", "damage": 250, "cost": [CardType.LIGHTNING, CardType.LIGHTNING, CardType.COLORLESS, CardType.COLORLESS], "text": "During your next turn, this Pokemon can't use attacks."}),
        ]

    def get_actions(self, state):
        if self.position != PokemonPosition.ACTIVE or _is_all_attacks_locked(self, state):
            return []
        actions = []
        for attack in self.attacks:
            if check_energy(list(attack.cost), list(self.energy)):
                for target in opponent_active(state):
                    actions.append(AttackAction(state.turn, self, attack, target))
        return actions

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            yield from _execute_ns_attack(self, action.attack, action.target, state)


class JTG026NsDarumaka(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "JTG"
        self.number = "026"
        self.id = "JTG-026"
        self.name = "N's Darumaka"
        self.hp = 80
        self.max_hp = 80
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.FIRE
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.WATER]
        self.resistance = []
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.attacks = [
            Attack({"name": "Rolling Tackle", "damage": 20, "cost": [CardType.COLORLESS, CardType.COLORLESS], "text": ""}),
            Attack({"name": "Flare", "damage": 50, "cost": [CardType.FIRE, CardType.FIRE, CardType.COLORLESS], "text": ""}),
        ]

    def get_actions(self, state):
        if self.position != PokemonPosition.ACTIVE or _is_all_attacks_locked(self, state):
            return []
        actions = []
        for attack in self.attacks:
            if check_energy(list(attack.cost), list(self.energy)):
                for target in opponent_active(state):
                    actions.append(AttackAction(state.turn, self, attack, target))
        return actions

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            yield from _execute_ns_attack(self, action.attack, action.target, state)


class JTG027NsDarmanitan(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "JTG"
        self.number = "027"
        self.id = "JTG-027"
        self.name = "N's Darmanitan"
        self.hp = 140
        self.max_hp = 140
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.STAGE_1
        self.cardType = CardType.FIRE
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.WATER]
        self.resistance = []
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = ["N's Darumaka"]
        self.evolved = []
        self.attacks = [
            Attack({"name": "Back Draft", "damage": 30, "cost": [CardType.COLORLESS, CardType.COLORLESS], "text": "30x each Basic Energy in opponent's discard pile."}),
            Attack({"name": "Flamebody Cannon", "damage": 90, "cost": [CardType.FIRE, CardType.FIRE, CardType.COLORLESS], "text": "Discard all Energy from this Pokemon, and do 90 damage to 1 of opponent's Benched Pokemon."}),
        ]

    def get_actions(self, state):
        if self.position != PokemonPosition.ACTIVE or _is_all_attacks_locked(self, state):
            return []
        actions = []
        for attack in self.attacks:
            if check_energy(list(attack.cost), list(self.energy)):
                for target in opponent_active(state):
                    actions.append(AttackAction(state.turn, self, attack, target))
        return actions

    def reduce_action(self, action, state):
        if isinstance(action, EvolvePokemonAction):
            ptcg_reducer.reduce_evolve_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            yield from _execute_ns_attack(self, action.attack, action.target, state)


class JTG116NsReshiram(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "JTG"
        self.number = "116"
        self.id = "JTG-116"
        self.name = "N's Reshiram"
        self.hp = 130
        self.max_hp = 130
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.DRAGON
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = []
        self.resistance = []
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.attacks = [
            Attack({"name": "Powerful Rage", "damage": 20, "cost": [CardType.FIRE, CardType.LIGHTNING], "text": "20x each damage counter on this Pokemon."}),
            Attack({"name": "Virtuous Flame", "damage": 170, "cost": [CardType.FIRE, CardType.FIRE, CardType.LIGHTNING, CardType.COLORLESS], "text": ""}),
        ]

    def get_actions(self, state):
        if self.position != PokemonPosition.ACTIVE or _is_all_attacks_locked(self, state):
            return []
        actions = []
        for attack in self.attacks:
            if check_energy(list(attack.cost), list(self.energy)):
                for target in opponent_active(state):
                    actions.append(AttackAction(state.turn, self, attack, target))
        return actions

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            yield from _execute_ns_attack(self, action.attack, action.target, state)


class MEG088Yveltal(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "MEG"
        self.number = "088"
        self.id = "MEG-088"
        self.name = "Yveltal"
        self.hp = 110
        self.max_hp = 110
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.DARK
        self.retreat = [CardType.COLORLESS]
        self.weakness = [CardType.LIGHTNING]
        self.resistance = [CardType.FIGHTING]
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.attacks = [
            Attack({"name": "Clutch", "damage": 20, "cost": [CardType.DARK], "text": "During your opponent's next turn, the Defending Pokemon can't retreat."}),
            Attack({"name": "Dark Feather", "damage": 110, "cost": [CardType.DARK, CardType.DARK, CardType.COLORLESS], "text": ""}),
        ]

    def get_actions(self, state):
        if self.position != PokemonPosition.ACTIVE:
            return []
        actions = []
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


class TWM131Tatsugiri(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TWM"
        self.number = "131"
        self.id = "TWM-131"
        self.name = "Tatsugiri"
        self.hp = 70
        self.max_hp = 70
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.DRAGON
        self.retreat = [CardType.COLORLESS]
        self.weakness = []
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
                    "name": "Attract Customers",
                    "abilityType": AbilityType.ACTIVE_ABILITY,
                    "onceUsedPerTurn": True,
                    "text": "Once during your turn, if this Pokemon is in the Active Spot, look at the top 6 cards of your deck, reveal a Supporter card you find there, and put it into your hand. Shuffle the other cards back into your deck.",
                }
            )
        ]
        self.attacks = [
            Attack({"name": "Surf", "damage": 50, "cost": [CardType.FIRE, CardType.WATER], "text": ""})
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
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            yield from reduce_attack_action(action, state)
        elif isinstance(action, UseAbilityAction):
            player = current_player(state)
            top6 = player.left[: min(6, len(player.left))]
            supporters = [c for c in top6 if isinstance(c, SupporterCard)]
            if supporters:
                pick_spec = choose_card_actions(
                    player.id,
                    player.id,
                    0,
                    1,
                    supporters,
                    tips="Attract Customers: Choose up to 1 Supporter from top 6 cards to put into your hand.",
                    source=self,
                )
                chosen = yield from reduce_choose_card_actions(pick_spec, state)
                if chosen and chosen[0] in player.left:
                    ptcg_utils.move_cards(
                        chosen[0],
                        (player.id, CardPosition.LEFT),
                        (player.id, CardPosition.HAND),
                        state,
                    )
            shuffle_cards(player.left, state)
            self.abilityUsed = True


class SFA039PecharuntEX(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "SFA"
        self.number = "039"
        self.id = "SFA-039"
        self.name = "Pecharunt ex"
        self.hp = 190
        self.max_hp = 190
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
        self.abilityUsed = False
        self.ability = [
            ActiveAbility(
                {
                    "name": "Subjugating Chains",
                    "abilityType": AbilityType.ACTIVE_ABILITY,
                    "onceUsedPerTurn": True,
                    "text": "Once during your turn, you may switch 1 of your Benched Darkness Pokemon (except Pecharunt ex) with your Active Pokemon. If you do, the new Active Pokemon is now Poisoned.",
                }
            )
        ]
        self.attacks = [
            Attack({"name": "Irritated Burst", "damage": 60, "cost": [CardType.DARK, CardType.DARK], "text": "60x each Prize card your opponent has taken."})
        ]

    @staticmethod
    def _dark_bench_targets(player) -> list[PokemonCard]:
        return [
            m
            for m in player.bench
            if getattr(m, "cardType", None) == CardType.DARK and m.name != "Pecharunt ex"
        ]

    def get_actions(self, state):
        actions = []
        player = current_player(state)
        if self.position == PokemonPosition.ACTIVE:
            for attack in self.attacks:
                if check_energy(list(attack.cost), list(self.energy)):
                    for target in opponent_active(state):
                        actions.append(AttackAction(state.turn, self, attack, target))
        if (
            not self.abilityUsed
            and not player.onceUsedTurn.get("Subjugating Chains", False)
            and player.active
            and self._dark_bench_targets(player)
        ):
            actions.append(UseAbilityAction(state.turn, self, self.ability[0]))
        return actions

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            opp = opponent_player(state)
            taken = max(0, 6 - len(opp.prize))
            dyn_atk = Attack({
                "name": action.attack.name,
                "damage": 60 * taken,
                "cost": list(action.attack.cost),
                "text": action.attack.text,
            })
            yield from reduce_attack_action(AttackAction(state.turn, self, dyn_atk, action.target), state)
        elif isinstance(action, UseAbilityAction):
            player = current_player(state)
            targets = self._dark_bench_targets(player)
            if targets and player.active:
                pick_spec = choose_card_actions(
                    player.id,
                    player.id,
                    1,
                    1,
                    targets,
                    indexed=True,
                    tips="Subjugating Chains: Choose 1 Benched Darkness Pokemon to switch to Active (it becomes Poisoned).",
                    source=self,
                )
                chosen = (yield from reduce_choose_card_actions(pick_spec, state))[0]
                if chosen in player.bench and player.active:
                    ptcg_utils.switch_pokemon(chosen, player.active[0], player)
                    if hasattr(chosen, "specialConditions"):
                        chosen.specialConditions.add(SpecialCondition.POISONED)
                    chosen._is_poisoned = True
            self.abilityUsed = True
            player.onceUsedTurn["Subjugating Chains"] = True


class SSP170Cyrano(SupporterCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "SSP"
        self.number = "170"
        self.id = "SSP-170"
        self.name = "Cyrano"
        self.cardType = CardType.NONE
        self.text = "Search your deck for up to 3 Pokemon ex, reveal them, and put them into your hand. Then, shuffle your deck."

    def get_actions(self, state):
        player = current_player(state)
        if not player.supporterPlayedTurn and len(player.left) > 0:
            return [UseSupporterAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseSupporterAction):
            return
        player = current_player(state)
        player.supporterPlayedTurn = True
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        ex_cards = [
            c
            for c in player.left
            if isinstance(c, PokemonCard) and getattr(c, "pokemonType", None) == PokemonType.EX
        ]
        if ex_cards:
            pick_spec = choose_card_actions(
                player.id,
                player.id,
                0,
                min(3, len(ex_cards)),
                ex_cards,
                tips="Cyrano: Choose up to 3 Pokemon ex from your deck.",
                source=self,
            )
            chosen = yield from reduce_choose_card_actions(pick_spec, state)
            for card in chosen:
                if card in player.left:
                    ptcg_utils.move_cards(card, (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
        shuffle_cards(player.left, state)


class DRI176TeamRocketsPetrel(SupporterCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "176"
        self.id = "DRI-176"
        self.name = "Team Rocket's Petrel"
        self.cardType = CardType.NONE
        self.text = "Search your deck for a Trainer card, reveal it, and put it into your hand. Then, shuffle your deck."

    def get_actions(self, state):
        player = current_player(state)
        if not player.supporterPlayedTurn and len(player.left) > 0:
            return [UseSupporterAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseSupporterAction):
            return
        player = current_player(state)
        player.supporterPlayedTurn = True
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        trainers = [c for c in player.left if isinstance(c, TrainerCard)]
        if trainers:
            pick_spec = choose_card_actions(
                player.id,
                player.id,
                0,
                1,
                trainers,
                tips="Team Rocket's Petrel: Choose up to 1 Trainer card from your deck.",
                source=self,
            )
            chosen = yield from reduce_choose_card_actions(pick_spec, state)
            if chosen and chosen[0] in player.left:
                ptcg_utils.move_cards(chosen[0], (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
        shuffle_cards(player.left, state)


class JTG143BlackBeltsTraining(SupporterCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "JTG"
        self.number = "143"
        self.id = "JTG-143"
        self.name = "Black Belt's Training"
        self.cardType = CardType.NONE
        self.text = "During this turn, attacks used by your Pokemon do 40 more damage to your opponent's Active Pokemon ex (before applying Weakness and Resistance)."

    def get_actions(self, state):
        player = current_player(state)
        if not player.supporterPlayedTurn:
            return [UseSupporterAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseSupporterAction):
            return
        player = current_player(state)
        player.supporterPlayedTurn = True
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        player.ex_damage_bonus = int(getattr(player, "ex_damage_bonus", 0)) + 40


class JTG153NsPPUp(ItemCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "JTG"
        self.number = "153"
        self.id = "JTG-153"
        self.name = "N's PP Up"
        self.cardType = CardType.NONE
        self.text = "Attach a Basic Energy card from your discard pile to 1 of your Benched N's Pokemon."

    def get_actions(self, state):
        player = current_player(state)
        has_e = any(c.superType == SuperType.ENERGY and c.energyType == EnergyType.BASIC for c in player.discard)
        has_ns = any(is_ns_pokemon(m) for m in player.bench)
        if has_e and has_ns:
            return [UseItemAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseItemAction):
            return
        player = current_player(state)
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        energies = [c for c in player.discard if c.superType == SuperType.ENERGY and c.energyType == EnergyType.BASIC]
        ns_bench = [m for m in player.bench if is_ns_pokemon(m)]
        if not energies or not ns_bench:
            return
        e_spec = choose_card_actions(
            player.id,
            player.id,
            1,
            1,
            energies,
            indexed=True,
            tips="N's PP Up: Choose 1 Basic Energy from your discard pile.",
            source=self,
        )
        e_card = (yield from reduce_choose_card_actions(e_spec, state))[0]
        t_spec = choose_card_actions(
            player.id,
            player.id,
            1,
            1,
            ns_bench,
            indexed=True,
            tips=f"N's PP Up: Choose 1 Benched N's Pokemon to attach {e_card.name} to.",
            source=self,
        )
        target = (yield from reduce_choose_card_actions(t_spec, state))[0]
        target.energy.extend(e_card.provides)
        ptcg_utils.move_cards(
            e_card,
            (player.id, CardPosition.DISCARD),
            (player.id, CardPosition.BENCH_ATTACHMENT, target.index),
            state,
        )


class CRI082SpecialRedCard(ItemCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "CRI"
        self.number = "082"
        self.id = "CRI-082"
        self.name = "Special Red Card"
        self.cardType = CardType.NONE
        self.text = "You can use this card only if your opponent has 3 or fewer Prize cards remaining. Your opponent shuffles their hand and puts it on the bottom of their deck. If they put any cards on the bottom of their deck in this way, they draw 3 cards."

    def get_actions(self, state):
        opp = opponent_player(state)
        if len(opp.prize) <= 3 and len(opp.hand) > 0:
            return [UseItemAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseItemAction):
            return
        player = current_player(state)
        opp = opponent_player(state)
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        if opp.hand:
            cards_to_bottom = list(opp.hand)
            shuffle_cards(cards_to_bottom, state)
            ptcg_utils.move_cards(
                cards_to_bottom,
                (opp.id, CardPosition.HAND),
                (opp.id, CardPosition.LEFT),
                state,
            )
            draw_n = min(3, len(opp.left))
            if draw_n > 0:
                ptcg_utils.move_cards(
                    opp.left[:draw_n],
                    (opp.id, CardPosition.LEFT),
                    (opp.id, CardPosition.HAND),
                    state,
                )


class PRE095BindingMochi(ToolCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "PRE"
        self.number = "095"
        self.id = "PRE-095"
        self.name = "Binding Mochi"
        self.cardType = CardType.NONE
        self.poison_damage_bonus = 40
        self.hasAttached = False
        self.attachedTo = None
        self.text = "If the Pokemon this card is attached to is Poisoned, its attacks do 40 more damage to your opponent's Active Pokemon (before applying Weakness and Resistance)."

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
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, target_pos, target.index), state)
        self.hasAttached = True
        self.attachedTo = [target]


class TEF152HerosCape(ToolCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TEF"
        self.number = "152"
        self.id = "TEF-152"
        self.name = "Hero's Cape"
        self.cardType = CardType.NONE
        self.hp_bonus = 100
        self.hasAttached = False
        self.attachedTo = None
        self.text = "The Pokemon this card is attached to gets +100 HP."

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
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, target_pos, target.index), state)
        self.hasAttached = True
        self.attachedTo = [target]
        target.max_hp = pokemon_max_hp(target) + 100
        target.hp = int(target.hp) + 100


class JTG152NsCastle(StadiumCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "JTG"
        self.number = "152"
        self.id = "JTG-152"
        self.name = "N's Castle"
        self.cardType = CardType.NONE
        self.ns_free_retreat = True
        self.playedFrom = None
        self.text = "Each N's Pokemon in play (both yours and your opponent's) has no Retreat Cost."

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
            ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (None, CardPosition.STADIUM), state)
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
