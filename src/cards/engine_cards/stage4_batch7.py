from __future__ import annotations

import inspect

import ptcg.core.reducer as ptcg_reducer
import ptcg.utils.utils as ptcg_utils
from ptcg.core.ability import ActiveAbility, PassiveAbility
from ptcg.core.action import (
    AttachEnergyAction,
    AttackAction,
    EvolvePokemonAction,
    PlayPokemonAction,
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
)
from ptcg.core.enums import (
    AbilityTrigger,
    AbilityType,
    CardPosition,
    CardTag,
    CardType,
    Coin,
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
    reduce_choose_card_actions,
    reduce_recoil_damage,
)
from ptcg.utils.utils import (
    can_attach_tool,
    check_energy,
    current_all_pokemon,
    current_player,
    flip_coin,
    opponent_active,
    opponent_player,
    shuffle_cards,
)
from src.cards.engine_cards.stage2_batch3 import pokemon_max_hp
from src.cards.engine_cards.stage4_batch2 import (
    _is_bench_protected_from_attack_damage,
    trigger_powerglass_if_equipped,
)
from src.cards.engine_cards.stage4_batch4 import is_pokemon_ability_suppressed
from src.cards.engine_cards.stage4_batch5 import _rebuild_mon_energy
from src.cards.engine_cards.stage4_nzoroark import _is_all_attacks_locked


def is_cynthias_pokemon(card: object) -> bool:
    return isinstance(card, PokemonCard) and str(getattr(card, "name", "")).startswith("Cynthia's ")


def is_ethans_pokemon(card: object) -> bool:
    return isinstance(card, PokemonCard) and str(getattr(card, "name", "")).startswith("Ethan's ")


def has_damp_in_play(state) -> bool:
    for pl in (state.player1, state.player2):
        for mon in list(pl.active) + list(pl.bench):
            if getattr(mon, "has_damp", False) and not is_pokemon_ability_suppressed(mon, state):
                return True
    return False


def sync_neo_upper_and_bubbly(state) -> None:
    """Sync Neo Upper Energy ({ANY}{ANY} on Stage 2) and Bubbly Water Energy status immunity."""
    for pl in (state.player1, state.player2):
        for mon in list(pl.active) + list(pl.bench):
            changed = False
            is_s2 = getattr(mon, "stage", Stage.BASIC) == Stage.STAGE_2
            desired_neo = [CardType.ANY, CardType.ANY] if is_s2 else [CardType.COLORLESS]
            has_bubbly = False
            for att in getattr(mon, "attachment", []):
                if getattr(att, "is_neo_upper_energy", False) and list(att.provides) != desired_neo:
                    att.provides = list(desired_neo)
                    changed = True
                if getattr(att, "is_bubbly_water_energy", False):
                    has_bubbly = True
            if changed:
                _rebuild_mon_energy(mon)
            if has_bubbly and getattr(mon, "cardType", None) == CardType.WATER:
                if hasattr(mon, "specialConditions"):
                    mon.specialConditions.clear()
                mon._is_poisoned = False
        for zone in (pl.hand, pl.left, pl.discard, pl.prize):
            for card in zone:
                if getattr(card, "is_neo_upper_energy", False) and list(card.provides) != [CardType.COLORLESS]:
                    card.provides = [CardType.COLORLESS]


def execute_mega_water_attack(attacker: PokemonCard, attack: Attack, target: PokemonCard, state):
    """Shared executor for Mega Froslass ex & Mega Starmie ex attacks (also used by Mew ex Memory Helix)."""
    player = current_player(state)
    opp = opponent_player(state)
    name = attack.name

    if name == "Resentful Refrain":
        dyn = Attack({"name": name, "damage": 50 * len(opp.hand), "cost": list(attack.cost), "text": attack.text})
        yield from reduce_attack_action(AttackAction(state.turn, attacker, dyn, target), state)
        return

    if name == "Absolute Snow":
        yield from reduce_attack_action(AttackAction(state.turn, attacker, attack, target), state, auto_end_turn=False)
        if target in opp.active:
            if hasattr(target, "specialConditions"):
                target.specialConditions.add(SpecialCondition.ASLEEP)
        yield from trigger_powerglass_if_equipped(attacker, player, state)
        ptcg_utils.next_turn(state)
        return

    if name == "Jetting Blow":
        yield from reduce_attack_action(AttackAction(state.turn, attacker, attack, target), state, auto_end_turn=False)
        if opp.bench:
            b_spec = choose_card_actions(
                player.id,
                opp.id,
                1,
                1,
                list(opp.bench),
                indexed=True,
                tips="Jetting Blow: Choose 1 opponent Benched Pokemon to deal 50 damage to.",
                source=attacker,
            )
            b_tgt = (yield from reduce_choose_card_actions(b_spec, state))[0]
            if b_tgt in opp.bench and not _is_bench_protected_from_attack_damage(b_tgt, opp):
                b_tgt.hp = int(b_tgt.hp) - 50
                if b_tgt.hp <= 0:
                    yield from _handle_knockout(b_tgt, player, opp, state)
        yield from trigger_powerglass_if_equipped(attacker, player, state)
        ptcg_utils.next_turn(state)
        return

    if name == "Nebula Beam":
        orig_w = list(getattr(target, "weakness", []))
        orig_r = list(getattr(target, "resistance", []))
        orig_imm = getattr(target, "immune_to_ex_damage", False)
        orig_prot = getattr(target, "_protect_turn", None)
        target.weakness = []
        target.resistance = []
        target.immune_to_ex_damage = False
        target._protect_turn = None
        try:
            yield from reduce_attack_action(AttackAction(state.turn, attacker, attack, target), state)
        finally:
            target.weakness = orig_w
            target.resistance = orig_r
            target.immune_to_ex_damage = orig_imm
            target._protect_turn = orig_prot
        return

    yield from reduce_attack_action(AttackAction(state.turn, attacker, attack, target), state)


# =========================================================================
# CYNTHIA'S GARCHOMP EX DECK CARDS
# =========================================================================

class DRI102CynthiasGible(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "102"
        self.id = "DRI-102"
        self.name = "Cynthia's Gible"
        self.hp = 70
        self.max_hp = 70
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
        self.attacks = [Attack({"name": "Rock Hurl", "damage": 20, "cost": [CardType.FIGHTING], "text": "Not affected by Resistance."})]

    def get_actions(self, state):
        if self.position != PokemonPosition.ACTIVE or _is_all_attacks_locked(self, state):
            return []
        return [
            AttackAction(state.turn, self, atk, tgt)
            for atk in self.attacks
            if check_energy(list(atk.cost), list(self.energy))
            for tgt in opponent_active(state)
        ]

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            tgt = action.target
            orig_r = list(getattr(tgt, "resistance", []))
            tgt.resistance = []
            try:
                yield from reduce_attack_action(action, state)
            finally:
                tgt.resistance = orig_r


class DRI103CynthiasGabite(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "103"
        self.id = "DRI-103"
        self.name = "Cynthia's Gabite"
        self.hp = 100
        self.max_hp = 100
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.STAGE_1
        self.cardType = CardType.FIGHTING
        self.retreat = [CardType.COLORLESS]
        self.weakness = [CardType.GRASS]
        self.resistance = []
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Cynthia's Gible"]
        self.evolved = []
        self.abilityUsed = False
        self.ability = [
            ActiveAbility(
                {
                    "name": "Champion's Call",
                    "abilityType": AbilityType.ACTIVE_ABILITY,
                    "onceUsedPerTurn": True,
                    "text": "Once during your turn, search your deck for a Cynthia's Pokemon and put it into your hand.",
                }
            )
        ]
        self.attacks = [Attack({"name": "Dragonslice", "damage": 40, "cost": [CardType.FIGHTING], "text": ""})]

    def get_actions(self, state):
        actions = []
        player = current_player(state)
        if self.position == PokemonPosition.ACTIVE and not _is_all_attacks_locked(self, state):
            for atk in self.attacks:
                if check_energy(list(atk.cost), list(self.energy)):
                    for tgt in opponent_active(state):
                        actions.append(AttackAction(state.turn, self, atk, tgt))
        if not self.abilityUsed and len(player.left) > 0:
            actions.append(UseAbilityAction(state.turn, self, self.ability[0]))
        return actions

    def reduce_action(self, action, state):
        if isinstance(action, EvolvePokemonAction):
            ptcg_reducer.reduce_evolve_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            yield from reduce_attack_action(action, state)
        elif isinstance(action, UseAbilityAction):
            player = current_player(state)
            cands = [c for c in player.left if is_cynthias_pokemon(c)]
            if cands:
                p_spec = choose_card_actions(
                    player.id,
                    player.id,
                    0,
                    1,
                    cands,
                    tips="Champion's Call: Choose up to 1 Cynthia's Pokemon from your deck.",
                    source=self,
                )
                chosen = yield from reduce_choose_card_actions(p_spec, state)
                if chosen and chosen[0] in player.left:
                    ptcg_utils.move_cards(chosen[0], (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
            shuffle_cards(player.left, state)
            self.abilityUsed = True


class DRI104CynthiasGarchompEX(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "104"
        self.id = "DRI-104"
        self.name = "Cynthia's Garchomp ex"
        self.hp = 330
        self.max_hp = 330
        self.pokemonType = PokemonType.EX
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.STAGE_2
        self.cardType = CardType.FIGHTING
        self.retreat = []
        self.weakness = [CardType.GRASS]
        self.resistance = []
        self.prize = 2
        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Cynthia's Gabite"]
        self.evolved = []
        self.attacks = [
            Attack({"name": "Corkscrew Dive", "damage": 100, "cost": [CardType.FIGHTING], "text": "You may draw cards until you have 6 cards in your hand."}),
            Attack({"name": "Draconic Buster", "damage": 260, "cost": [CardType.FIGHTING, CardType.FIGHTING], "text": "Discard all Energy from this Pokemon."}),
        ]

    def get_actions(self, state):
        if self.position != PokemonPosition.ACTIVE or _is_all_attacks_locked(self, state):
            return []
        return [
            AttackAction(state.turn, self, atk, tgt)
            for atk in self.attacks
            if check_energy(list(atk.cost), list(self.energy))
            for tgt in opponent_active(state)
        ]

    def reduce_action(self, action, state):
        if isinstance(action, EvolvePokemonAction):
            ptcg_reducer.reduce_evolve_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            player = current_player(state)
            if action.attack.name == "Corkscrew Dive":
                yield from reduce_attack_action(action, state, auto_end_turn=False)
                need = max(0, 6 - len(player.hand))
                draw_n = min(need, len(player.left))
                if draw_n > 0:
                    ptcg_utils.move_cards(player.left[:draw_n], (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
                yield from trigger_powerglass_if_equipped(self, player, state)
                ptcg_utils.next_turn(state)
            elif action.attack.name == "Draconic Buster":
                yield from reduce_attack_action(action, state, auto_end_turn=False)
                if self in player.active:
                    for e_card in [c for c in list(self.attachment) if isinstance(c, EnergyCard)]:
                        ptcg_utils.move_cards(
                            e_card,
                            (player.id, CardPosition.ACTIVE_ATTACHMENT, self.index),
                            (player.id, CardPosition.DISCARD),
                            state,
                        )
                    self.energy.clear()
                yield from trigger_powerglass_if_equipped(self, player, state)
                ptcg_utils.next_turn(state)
            else:
                yield from reduce_attack_action(action, state)


class DRI007CynthiasRoselia(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "007"
        self.id = "DRI-007"
        self.name = "Cynthia's Roselia"
        self.hp = 70
        self.max_hp = 70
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
        self.attacks = [Attack({"name": "Spike Sting", "damage": 20, "cost": [CardType.COLORLESS], "text": ""})]

    def get_actions(self, state):
        if self.position != PokemonPosition.ACTIVE or _is_all_attacks_locked(self, state):
            return []
        return [
            AttackAction(state.turn, self, atk, tgt)
            for atk in self.attacks
            if check_energy(list(atk.cost), list(self.energy))
            for tgt in opponent_active(state)
        ]

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            yield from reduce_attack_action(action, state)


class DRI008CynthiasRoserade(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "008"
        self.id = "DRI-008"
        self.name = "Cynthia's Roserade"
        self.hp = 130
        self.max_hp = 130
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.STAGE_1
        self.cardType = CardType.GRASS
        self.retreat = [CardType.COLORLESS]
        self.weakness = [CardType.FIRE]
        self.resistance = []
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Cynthia's Roselia"]
        self.evolved = []
        self.cynthia_damage_buff = 30
        self.ability = [
            PassiveAbility(
                {
                    "name": "Cheer On to Glory",
                    "abilityType": AbilityType.PASSIVE_ABILITY,
                    "abilityTrigger": AbilityTrigger.OTHER,
                    "onceUsedPerTurn": False,
                    "text": "Attacks used by your Cynthia's Pokemon do 30 more damage to opponent's Active Pokemon (before W/R).",
                }
            )
        ]
        self.attacks = [Attack({"name": "Leaf Step", "damage": 80, "cost": [CardType.GRASS, CardType.COLORLESS, CardType.COLORLESS], "text": ""})]

    def get_actions(self, state):
        if self.position != PokemonPosition.ACTIVE or _is_all_attacks_locked(self, state):
            return []
        return [
            AttackAction(state.turn, self, atk, tgt)
            for atk in self.attacks
            if check_energy(list(atk.cost), list(self.energy))
            for tgt in opponent_active(state)
        ]

    def reduce_action(self, action, state):
        if isinstance(action, EvolvePokemonAction):
            ptcg_reducer.reduce_evolve_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            yield from reduce_attack_action(action, state)


class ASC039Psyduck(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "ASC"
        self.number = "039"
        self.id = "ASC-039"
        self.name = "Psyduck"
        self.hp = 70
        self.max_hp = 70
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.WATER
        self.retreat = [CardType.COLORLESS]
        self.weakness = [CardType.LIGHTNING]
        self.resistance = []
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.has_damp = True
        self.ability = [
            PassiveAbility(
                {
                    "name": "Damp",
                    "abilityType": AbilityType.PASSIVE_ABILITY,
                    "abilityTrigger": AbilityTrigger.OTHER,
                    "onceUsedPerTurn": False,
                    "text": "Pokemon in play lose any Ability that requires the Pokemon using it to Knock Out itself.",
                }
            )
        ]
        self.attacks = [Attack({"name": "Ram", "damage": 20, "cost": [CardType.COLORLESS, CardType.COLORLESS], "text": ""})]

    def get_actions(self, state):
        if self.position != PokemonPosition.ACTIVE or _is_all_attacks_locked(self, state):
            return []
        return [
            AttackAction(state.turn, self, atk, tgt)
            for atk in self.attacks
            if check_energy(list(atk.cost), list(self.energy))
            for tgt in opponent_active(state)
        ]

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            yield from reduce_attack_action(action, state)


class DRI129CynthiasSpiritomb(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "129"
        self.id = "DRI-129"
        self.name = "Cynthia's Spiritomb"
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
            Attack(
                {
                    "name": "Raging Curse",
                    "damage": 10,
                    "cost": [CardType.COLORLESS],
                    "text": "10 damage for each damage counter on all of your Benched Cynthia's Pokemon (ignores Weakness).",
                }
            )
        ]

    def get_actions(self, state):
        if self.position != PokemonPosition.ACTIVE or _is_all_attacks_locked(self, state):
            return []
        return [
            AttackAction(state.turn, self, atk, tgt)
            for atk in self.attacks
            if check_energy(list(atk.cost), list(self.energy))
            for tgt in opponent_active(state)
        ]

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            player = current_player(state)
            counters = sum(
                max(0, (pokemon_max_hp(m) - int(m.hp)) // 10)
                for m in player.bench
                if is_cynthias_pokemon(m)
            )
            dyn = Attack({"name": "Raging Curse", "damage": 10 * counters, "cost": list(action.attack.cost), "text": action.attack.text})
            tgt = action.target
            orig_w = list(getattr(tgt, "weakness", []))
            tgt.weakness = []
            try:
                yield from reduce_attack_action(AttackAction(state.turn, self, dyn, tgt), state)
            finally:
                tgt.weakness = orig_w


class DRI162CynthiasPowerWeight(ToolCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "162"
        self.id = "DRI-162"
        self.name = "Cynthia's Power Weight"
        self.cardType = CardType.NONE
        self.cynthia_hp_bonus = 70
        self.hasAttached = False
        self.attachedTo = None
        self.text = "The Cynthia's Pokemon this card is attached to gets +70 HP."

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
        target_pos = CardPosition.ACTIVE_ATTACHMENT if target.cardPosition == CardPosition.ACTIVE else CardPosition.BENCH_ATTACHMENT
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, target_pos, target.index), state)
        self.hasAttached = True
        self.attachedTo = [target]
        if is_cynthias_pokemon(target):
            target.max_hp = pokemon_max_hp(target) + 70
            target.hp = int(target.hp) + 70


class POR087RockyFightingEnergy(EnergyCard):
    """Special Energy (POR 087): provides {F}; prevents opponent attack effects on Fighting Pokemon."""

    def __init__(self) -> None:
        super().__init__()
        self.set_name = "POR"
        self.number = "087"
        self.id = "POR-087"
        self.name = "Rocky Fighting Energy"
        self.cardType = CardType.FIGHTING
        self.energyType = EnergyType.SPECIAL
        self.is_rocky_fighting_energy = True
        self.provides = [CardType.FIGHTING]
        self.text = "Provides {F}. Prevent all effects of attacks used by opponent's Pokemon done to the Fighting Pokemon this is attached to."

    def get_actions(self, state):
        player = current_player(state)
        if player.energyPlayedTurn or self not in player.hand:
            return []
        return [AttachEnergyAction(state.turn, self, mon) for mon in current_all_pokemon(state)]

    def reduce_action(self, action, state):
        if not isinstance(action, AttachEnergyAction):
            return
        player = current_player(state)
        target = action.target
        target_pos = CardPosition.ACTIVE_ATTACHMENT if target.cardPosition == CardPosition.ACTIVE else CardPosition.BENCH_ATTACHMENT
        target.energy.extend(self.provides)
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, target_pos, target.index), state)
        player.energyPlayedTurn = True


class TEF162NeoUpperEnergy(EnergyCard):
    """Special Energy ACE SPEC (TEF 162): provides {C}, or {ANY}{ANY} on Stage 2 Pokemon."""

    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TEF"
        self.number = "162"
        self.id = "TEF-162"
        self.name = "Neo Upper Energy"
        self.cardType = CardType.COLORLESS
        self.energyType = EnergyType.SPECIAL
        self.cardTag = CardTag.ACE_SPEC
        self.is_ace_spec = True
        self.is_neo_upper_energy = True
        self.provides = [CardType.COLORLESS]
        self.text = "Provides {C}, or 2 Energy of any type when attached to a Stage 2 Pokemon."

    def get_actions(self, state):
        player = current_player(state)
        if player.energyPlayedTurn or self not in player.hand:
            return []
        return [AttachEnergyAction(state.turn, self, mon) for mon in current_all_pokemon(state)]

    def reduce_action(self, action, state):
        if not isinstance(action, AttachEnergyAction):
            return
        player = current_player(state)
        target = action.target
        self.provides = (
            [CardType.ANY, CardType.ANY]
            if getattr(target, "stage", Stage.BASIC) == Stage.STAGE_2
            else [CardType.COLORLESS]
        )
        target_pos = CardPosition.ACTIVE_ATTACHMENT if target.cardPosition == CardPosition.ACTIVE else CardPosition.BENCH_ATTACHMENT
        target.energy.extend(self.provides)
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, target_pos, target.index), state)
        player.energyPlayedTurn = True


# =========================================================================
# ETHAN'S TYPHLOSION DECK CARDS
# =========================================================================

class DRI032EthansCyndaquil(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "032"
        self.id = "DRI-032"
        self.name = "Ethan's Cyndaquil"
        self.hp = 70
        self.max_hp = 70
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.FIRE
        self.retreat = [CardType.COLORLESS]
        self.weakness = [CardType.WATER]
        self.resistance = []
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.attacks = [Attack({"name": "Ember", "damage": 30, "cost": [CardType.FIRE], "text": "Discard an Energy from this Pokemon."})]

    def get_actions(self, state):
        if self.position != PokemonPosition.ACTIVE or _is_all_attacks_locked(self, state):
            return []
        return [
            AttackAction(state.turn, self, atk, tgt)
            for atk in self.attacks
            if check_energy(list(atk.cost), list(self.energy))
            for tgt in opponent_active(state)
        ]

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            player = current_player(state)
            yield from reduce_attack_action(action, state, auto_end_turn=False)
            es = [c for c in list(self.attachment) if isinstance(c, EnergyCard)]
            if self in player.active and es:
                e_spec = choose_card_actions(
                    player.id,
                    player.id,
                    1,
                    1,
                    es,
                    indexed=True,
                    tips="Ember: Choose 1 Energy on Ethan's Cyndaquil to discard.",
                    source=self,
                )
                e_card = (yield from reduce_choose_card_actions(e_spec, state))[0]
                if e_card in self.attachment:
                    ptcg_utils.move_cards(
                        e_card,
                        (player.id, CardPosition.ACTIVE_ATTACHMENT, self.index),
                        (player.id, CardPosition.DISCARD),
                        state,
                    )
                    _rebuild_mon_energy(self)
            yield from trigger_powerglass_if_equipped(self, player, state)
            ptcg_utils.next_turn(state)


class DRI033EthansQuilava(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "033"
        self.id = "DRI-033"
        self.name = "Ethan's Quilava"
        self.hp = 100
        self.max_hp = 100
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.STAGE_1
        self.cardType = CardType.FIRE
        self.retreat = [CardType.COLORLESS]
        self.weakness = [CardType.WATER]
        self.resistance = []
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Ethan's Cyndaquil"]
        self.evolved = []
        self.abilityUsed = False
        self.ability = [
            ActiveAbility(
                {
                    "name": "Bonded by the Journey",
                    "abilityType": AbilityType.ACTIVE_ABILITY,
                    "onceUsedPerTurn": True,
                    "text": "Once during your turn, search your deck for an Ethan's Adventure card and put it into your hand.",
                }
            )
        ]
        self.attacks = [Attack({"name": "Combustion", "damage": 40, "cost": [CardType.FIRE], "text": ""})]

    def get_actions(self, state):
        actions = []
        player = current_player(state)
        if self.position == PokemonPosition.ACTIVE and not _is_all_attacks_locked(self, state):
            for atk in self.attacks:
                if check_energy(list(atk.cost), list(self.energy)):
                    for tgt in opponent_active(state):
                        actions.append(AttackAction(state.turn, self, atk, tgt))
        if not self.abilityUsed and len(player.left) > 0:
            actions.append(UseAbilityAction(state.turn, self, self.ability[0]))
        return actions

    def reduce_action(self, action, state):
        if isinstance(action, EvolvePokemonAction):
            ptcg_reducer.reduce_evolve_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            yield from reduce_attack_action(action, state)
        elif isinstance(action, UseAbilityAction):
            player = current_player(state)
            advs = [c for c in player.left if getattr(c, "name", "") == "Ethan's Adventure"]
            if advs:
                p_spec = choose_card_actions(
                    player.id,
                    player.id,
                    0,
                    1,
                    advs,
                    tips="Bonded by the Journey: Choose up to 1 Ethan's Adventure from your deck.",
                    source=self,
                )
                chosen = yield from reduce_choose_card_actions(p_spec, state)
                if chosen and chosen[0] in player.left:
                    ptcg_utils.move_cards(chosen[0], (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
            shuffle_cards(player.left, state)
            self.abilityUsed = True


class DRI034EthansTyphlosion(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "034"
        self.id = "DRI-034"
        self.name = "Ethan's Typhlosion"
        self.hp = 170
        self.max_hp = 170
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.STAGE_2
        self.cardType = CardType.FIRE
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.WATER]
        self.resistance = []
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Ethan's Quilava"]
        self.evolved = []
        self.attacks = [
            Attack({"name": "Buddy Blast", "damage": 40, "cost": [CardType.FIRE], "text": "60 more damage for each Ethan's Adventure in your discard pile."}),
            Attack({"name": "Steam Artillery", "damage": 160, "cost": [CardType.FIRE, CardType.FIRE, CardType.COLORLESS], "text": ""}),
        ]

    def get_actions(self, state):
        if self.position != PokemonPosition.ACTIVE or _is_all_attacks_locked(self, state):
            return []
        return [
            AttackAction(state.turn, self, atk, tgt)
            for atk in self.attacks
            if check_energy(list(atk.cost), list(self.energy))
            for tgt in opponent_active(state)
        ]

    def reduce_action(self, action, state):
        if isinstance(action, EvolvePokemonAction):
            ptcg_reducer.reduce_evolve_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            if action.attack.name == "Buddy Blast":
                player = current_player(state)
                cnt = sum(1 for c in player.discard if getattr(c, "name", "") == "Ethan's Adventure")
                dyn = Attack({"name": "Buddy Blast", "damage": 40 + 60 * cnt, "cost": list(action.attack.cost), "text": action.attack.text})
                yield from reduce_attack_action(AttackAction(state.turn, self, dyn, action.target), state)
            else:
                yield from reduce_attack_action(action, state)


class SSP021Victini(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "SSP"
        self.number = "021"
        self.id = "SSP-021"
        self.name = "Victini"
        self.hp = 70
        self.max_hp = 70
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.FIRE
        self.retreat = [CardType.COLORLESS]
        self.weakness = [CardType.WATER]
        self.resistance = []
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.fire_evo_damage_buff = 10
        self.ability = [
            PassiveAbility(
                {
                    "name": "Victory Cheer",
                    "abilityType": AbilityType.PASSIVE_ABILITY,
                    "abilityTrigger": AbilityTrigger.OTHER,
                    "onceUsedPerTurn": False,
                    "text": "Attacks used by your Evolution Fire Pokemon do 10 more damage to opponent's Active Pokemon (before W/R).",
                }
            )
        ]
        self.attacks = [Attack({"name": "Flare", "damage": 30, "cost": [CardType.FIRE, CardType.COLORLESS], "text": ""})]

    def get_actions(self, state):
        if self.position != PokemonPosition.ACTIVE or _is_all_attacks_locked(self, state):
            return []
        return [
            AttackAction(state.turn, self, atk, tgt)
            for atk in self.attacks
            if check_energy(list(atk.cost), list(self.energy))
            for tgt in opponent_active(state)
        ]

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            yield from reduce_attack_action(action, state)


class DRI165EthansAdventure(SupporterCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "165"
        self.id = "DRI-165"
        self.name = "Ethan's Adventure"
        self.cardType = CardType.NONE
        self.text = "Search your deck for up to 3 in any combination of Ethan's Pokemon and Basic Fire Energy cards and put them into your hand."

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
        cands = [
            c
            for c in player.left
            if is_ethans_pokemon(c)
            or (c.superType == SuperType.ENERGY and c.energyType == EnergyType.BASIC and c.cardType == CardType.FIRE)
        ]
        if cands:
            p_spec = choose_card_actions(
                player.id,
                player.id,
                0,
                min(3, len(cands)),
                cands,
                tips="Ethan's Adventure: Choose up to 3 Ethan's Pokemon and/or Basic Fire Energy.",
                source=self,
            )
            chosen = yield from reduce_choose_card_actions(p_spec, state)
            for c in chosen:
                if c in player.left:
                    ptcg_utils.move_cards(c, (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
        shuffle_cards(player.left, state)


class JTG156RedeemableTicket(ItemCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "JTG"
        self.number = "156"
        self.id = "JTG-156"
        self.name = "Redeemable Ticket"
        self.cardType = CardType.NONE
        self.text = "Shuffle your Prize cards onto the bottom of your deck, then take that many cards from the top of your deck as new Prize cards."

    def get_actions(self, state):
        if len(current_player(state).prize) > 0:
            return [UseItemAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseItemAction):
            return
        player = current_player(state)
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        n_prizes = len(player.prize)
        if n_prizes <= 0:
            return
        old_prizes = list(player.prize)
        player.prize.clear()
        shuffle_cards(old_prizes, state)
        player.left.extend(old_prizes)
        new_prizes = player.left[:n_prizes]
        del player.left[:n_prizes]
        player.prize.extend(new_prizes)
        for idx, c in enumerate(player.prize, 1):
            c.cardPosition = CardPosition.PRIZE
            c.index = idx
        for idx, c in enumerate(player.left, 1):
            c.cardPosition = CardPosition.LEFT
            c.index = idx


# =========================================================================
# MEGA VENUSAUR EX DECK CARDS
# =========================================================================

class MEG001Bulbasaur(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "MEG"
        self.number = "001"
        self.id = "MEG-001"
        self.name = "Bulbasaur"
        self.hp = 80
        self.max_hp = 80
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.GRASS
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.FIRE]
        self.resistance = []
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.attacks = [Attack({"name": "Bind Down", "damage": 10, "cost": [CardType.GRASS], "text": "During your opponent's next turn, the Defending Pokemon can't retreat."})]

    def get_actions(self, state):
        if self.position != PokemonPosition.ACTIVE or _is_all_attacks_locked(self, state):
            return []
        return [
            AttackAction(state.turn, self, atk, tgt)
            for atk in self.attacks
            if check_energy(list(atk.cost), list(self.energy))
            for tgt in opponent_active(state)
        ]

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            yield from reduce_attack_action(action, state)


class MEG002Ivysaur(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "MEG"
        self.number = "002"
        self.id = "MEG-002"
        self.name = "Ivysaur"
        self.hp = 110
        self.max_hp = 110
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.STAGE_1
        self.cardType = CardType.GRASS
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.FIRE]
        self.resistance = []
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Bulbasaur"]
        self.evolved = []
        self.attacks = [Attack({"name": "Razor Leaf", "damage": 60, "cost": [CardType.GRASS, CardType.GRASS], "text": ""})]

    def get_actions(self, state):
        if self.position != PokemonPosition.ACTIVE or _is_all_attacks_locked(self, state):
            return []
        return [
            AttackAction(state.turn, self, atk, tgt)
            for atk in self.attacks
            if check_energy(list(atk.cost), list(self.energy))
            for tgt in opponent_active(state)
        ]

    def reduce_action(self, action, state):
        if isinstance(action, EvolvePokemonAction):
            ptcg_reducer.reduce_evolve_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            yield from reduce_attack_action(action, state)


class MEG003MegaVenusaurEX(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "MEG"
        self.number = "003"
        self.id = "MEG-003"
        self.name = "Mega Venusaur ex"
        self.hp = 380
        self.max_hp = 380
        self.pokemonType = PokemonType.EX
        self.pokemonRule = PokemonRule.NONE
        self.is_mega_ex = True
        self.stage = Stage.STAGE_2
        self.cardType = CardType.GRASS
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.FIRE]
        self.resistance = []
        self.prize = 3
        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Ivysaur"]
        self.evolved = []
        self._solar_transfer_turn = -1
        self._solar_transfer_uses = 0
        self.ability = [
            ActiveAbility(
                {
                    "name": "Solar Transfer",
                    "abilityType": AbilityType.ACTIVE_ABILITY,
                    "onceUsedPerTurn": False,
                    "text": "As often as you like during your turn, move a Basic Grass Energy from 1 of your Pokemon to another of your Pokemon.",
                }
            )
        ]
        self.attacks = [
            Attack({"name": "Jungle Dump", "damage": 240, "cost": [CardType.GRASS, CardType.GRASS, CardType.GRASS, CardType.GRASS], "text": "Heal 30 damage from this Pokemon."})
        ]

    @staticmethod
    def _basic_grass_on(mon: PokemonCard) -> list[EnergyCard]:
        return [
            c
            for c in getattr(mon, "attachment", [])
            if isinstance(c, EnergyCard) and c.energyType == EnergyType.BASIC and c.cardType == CardType.GRASS
        ]

    def get_actions(self, state):
        actions = []
        if self.position == PokemonPosition.ACTIVE and not _is_all_attacks_locked(self, state):
            for atk in self.attacks:
                if check_energy(list(atk.cost), list(self.energy)):
                    for tgt in opponent_active(state):
                        actions.append(AttackAction(state.turn, self, atk, tgt))

        uses = self._solar_transfer_uses if self._solar_transfer_turn == state.turn_number else 0
        all_mons = current_all_pokemon(state)
        if uses < 8 and len(all_mons) >= 2 and any(self._basic_grass_on(m) for m in all_mons):
            actions.append(UseAbilityAction(state.turn, self, self.ability[0]))
        return actions

    def reduce_action(self, action, state):
        if isinstance(action, EvolvePokemonAction):
            ptcg_reducer.reduce_evolve_pokemon_action(action, state)
        elif isinstance(action, UseAbilityAction):
            player = current_player(state)
            all_mons = current_all_pokemon(state)
            sources = [m for m in all_mons if self._basic_grass_on(m)]
            if len(all_mons) < 2 or not sources:
                return
            s_spec = choose_card_actions(
                player.id,
                player.id,
                1,
                1,
                sources,
                indexed=True,
                tips="Solar Transfer: Choose 1 of your Pokemon to move a Basic Grass Energy from.",
                source=self,
            )
            src_mon = (yield from reduce_choose_card_actions(s_spec, state))[0]
            e_card = self._basic_grass_on(src_mon)[0]
            dests = [m for m in all_mons if m is not src_mon]
            d_spec = choose_card_actions(
                player.id,
                player.id,
                1,
                1,
                dests,
                indexed=True,
                tips=f"Solar Transfer: Choose another of your Pokemon to move Basic Grass Energy to.",
                source=self,
            )
            dst_mon = (yield from reduce_choose_card_actions(d_spec, state))[0]
            src_pos = CardPosition.ACTIVE_ATTACHMENT if src_mon.cardPosition == CardPosition.ACTIVE else CardPosition.BENCH_ATTACHMENT
            dst_pos = CardPosition.ACTIVE_ATTACHMENT if dst_mon.cardPosition == CardPosition.ACTIVE else CardPosition.BENCH_ATTACHMENT
            ptcg_utils.move_cards(e_card, (player.id, src_pos, src_mon.index), (player.id, dst_pos, dst_mon.index), state)
            _rebuild_mon_energy(src_mon)
            _rebuild_mon_energy(dst_mon)
            if self._solar_transfer_turn != state.turn_number:
                self._solar_transfer_turn = state.turn_number
                self._solar_transfer_uses = 0
            self._solar_transfer_uses += 1
        elif isinstance(action, AttackAction):
            player = current_player(state)
            yield from reduce_attack_action(action, state, auto_end_turn=False)
            if self in player.active:
                self.hp = min(pokemon_max_hp(self), int(self.hp) + 30)
            yield from trigger_powerglass_if_equipped(self, player, state)
            ptcg_utils.next_turn(state)


class MEG012Celebi(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "MEG"
        self.number = "012"
        self.id = "MEG-012"
        self.name = "Celebi"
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
        self.attacks = [
            Attack({"name": "Traverse Time", "damage": 0, "cost": [CardType.GRASS], "text": "Search your deck for up to 3 Grass Pokemon and/or Stadium cards and put them into your hand."}),
            Attack({"name": "Solar Cutter", "damage": 30, "cost": [CardType.GRASS], "text": ""}),
        ]

    def get_actions(self, state):
        if self.position != PokemonPosition.ACTIVE or _is_all_attacks_locked(self, state):
            return []
        return [
            AttackAction(state.turn, self, atk, tgt)
            for atk in self.attacks
            if check_energy(list(atk.cost), list(self.energy))
            for tgt in opponent_active(state)
        ]

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            if action.attack.name == "Traverse Time":
                player = current_player(state)
                cands = [
                    c
                    for c in player.left
                    if (isinstance(c, PokemonCard) and c.cardType == CardType.GRASS)
                    or isinstance(c, StadiumCard)
                ]
                if cands:
                    p_spec = choose_card_actions(
                        player.id,
                        player.id,
                        0,
                        min(3, len(cands)),
                        cands,
                        tips="Traverse Time: Choose up to 3 Grass Pokemon and/or Stadiums.",
                        source=self,
                    )
                    chosen = yield from reduce_choose_card_actions(p_spec, state)
                    for c in chosen:
                        if c in player.left:
                            ptcg_utils.move_cards(c, (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
                shuffle_cards(player.left, state)
                yield from trigger_powerglass_if_equipped(self, player, state)
                ptcg_utils.next_turn(state)
            else:
                yield from reduce_attack_action(action, state)


class SFA006TapuBulu(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "SFA"
        self.number = "006"
        self.id = "SFA-006"
        self.name = "Tapu Bulu"
        self.hp = 140
        self.max_hp = 140
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.GRASS
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.FIRE]
        self.resistance = []
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.attacks = [Attack({"name": "Wood Hammer", "damage": 220, "cost": [CardType.GRASS, CardType.GRASS, CardType.COLORLESS, CardType.COLORLESS], "text": "30 recoil damage to self."})]

    def get_actions(self, state):
        if self.position != PokemonPosition.ACTIVE or _is_all_attacks_locked(self, state):
            return []
        return [
            AttackAction(state.turn, self, atk, tgt)
            for atk in self.attacks
            if check_energy(list(atk.cost), list(self.energy))
            for tgt in opponent_active(state)
        ]

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            player = current_player(state)
            yield from reduce_attack_action(action, state, auto_end_turn=False)
            if self in player.active:
                yield from reduce_recoil_damage(self, 30, state)
            yield from trigger_powerglass_if_equipped(self, player, state)
            ptcg_utils.next_turn(state)


class PRE086Regigigas(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "PRE"
        self.number = "086"
        self.id = "PRE-086"
        self.name = "Regigigas"
        self.hp = 160
        self.max_hp = 160
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.COLORLESS
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.FIGHTING]
        self.resistance = []
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.attacks = [
            Attack({"name": "Jewel Breaker", "damage": 100, "cost": [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS], "text": "If opponent's Active is a Tera Pokemon, +230 damage."})
        ]

    def get_actions(self, state):
        if self.position != PokemonPosition.ACTIVE or _is_all_attacks_locked(self, state):
            return []
        return [
            AttackAction(state.turn, self, atk, tgt)
            for atk in self.attacks
            if check_energy(list(atk.cost), list(self.energy))
            for tgt in opponent_active(state)
        ]

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            dmg = 330 if getattr(action.target, "pokemonRule", None) == PokemonRule.TERA else 100
            dyn = Attack({"name": "Jewel Breaker", "damage": dmg, "cost": list(action.attack.cost), "text": action.attack.text})
            yield from reduce_attack_action(AttackAction(state.turn, self, dyn, action.target), state)


class SSP189TeraOrb(ItemCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "SSP"
        self.number = "189"
        self.id = "SSP-189"
        self.name = "Tera Orb"
        self.cardType = CardType.NONE
        self.text = "Search your deck for a Tera Pokemon and put it into your hand. Then, shuffle your deck."

    def get_actions(self, state):
        if len(current_player(state).left) > 0:
            return [UseItemAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseItemAction):
            return
        player = current_player(state)
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        teras = [c for c in player.left if isinstance(c, PokemonCard) and getattr(c, "pokemonRule", None) == PokemonRule.TERA]
        if teras:
            p_spec = choose_card_actions(
                player.id,
                player.id,
                0,
                1,
                teras,
                tips="Tera Orb: Choose up to 1 Tera Pokemon from your deck.",
                source=self,
            )
            chosen = yield from reduce_choose_card_actions(p_spec, state)
            if chosen and chosen[0] in player.left:
                ptcg_utils.move_cards(chosen[0], (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
        shuffle_cards(player.left, state)


class TWM162ScoopUpCyclone(ItemCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TWM"
        self.number = "162"
        self.id = "TWM-162"
        self.name = "Scoop Up Cyclone"
        self.cardType = CardType.NONE
        self.cardTag = CardTag.ACE_SPEC
        self.is_ace_spec = True
        self.text = "Put 1 of your Pokemon and all attached cards into your hand."

    def get_actions(self, state):
        player = current_player(state)
        # Cannot scoop your sole Active if you have no Bench to replace it
        if player.bench:
            return [UseItemAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseItemAction):
            return
        player = current_player(state)
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        if not player.bench:
            return
        cands = current_all_pokemon(state)
        p_spec = choose_card_actions(
            player.id,
            player.id,
            1,
            1,
            cands,
            indexed=True,
            tips="Scoop Up Cyclone: Choose 1 of your Pokemon to return to your hand with all attached cards.",
            source=self,
        )
        mon = (yield from reduce_choose_card_actions(p_spec, state))[0]
        was_active = mon in player.active

        to_hand = [mon]
        for att in list(mon.attachment):
            if isinstance(att, ToolCard):
                att.hasAttached = False
                att.attachedTo = None
            if getattr(att, "is_ignition_energy", False) or getattr(att, "is_neo_upper_energy", False):
                att.provides = [CardType.COLORLESS]
            to_hand.append(att)
        for ev in list(mon.evolved):
            to_hand.append(ev)
        mon.attachment.clear()
        mon.energy.clear()
        mon.evolved.clear()
        base_hp = int(type(mon)().hp)
        mon.hp = base_hp
        mon.max_hp = base_hp
        mon.position = PokemonPosition.BENCH

        if was_active:
            player.active.remove(mon)
        elif mon in player.bench:
            player.bench.remove(mon)

        for c in to_hand:
            player.hand.append(c)
        for idx, c in enumerate(player.hand, 1):
            c.cardPosition = CardPosition.HAND
            c.index = idx

        if was_active and player.bench:
            r_spec = choose_card_actions(
                player.id,
                player.id,
                1,
                1,
                list(player.bench),
                indexed=True,
                tips="Scoop Up Cyclone: Choose a Benched Pokemon to promote to Active.",
                source=self,
            )
            repl = (yield from reduce_choose_card_actions(r_spec, state))[0]
            if repl in player.bench:
                player.bench.remove(repl)
                repl.position = PokemonPosition.ACTIVE
                repl.cardPosition = CardPosition.ACTIVE
                repl.index = 1
                for att in getattr(repl, "attachment", []):
                    att.cardPosition = CardPosition.ACTIVE_ATTACHMENT
                    att.index = 1
                player.active.append(repl)

        for idx, bmon in enumerate(player.bench, 1):
            bmon.cardPosition = CardPosition.BENCH
            bmon.index = idx
            for att in getattr(bmon, "attachment", []):
                att.cardPosition = CardPosition.BENCH_ATTACHMENT
                att.index = idx


# =========================================================================
# MEGA STARMIE EX DECK CARDS
# =========================================================================

class ASC046Snorunt(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "ASC"
        self.number = "046"
        self.id = "ASC-046"
        self.name = "Snorunt"
        self.hp = 70
        self.max_hp = 70
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.WATER
        self.retreat = [CardType.COLORLESS]
        self.weakness = [CardType.METAL]
        self.resistance = []
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.attacks = [Attack({"name": "Chilly", "damage": 10, "cost": [CardType.WATER], "text": ""})]

    def get_actions(self, state):
        if self.position != PokemonPosition.ACTIVE or _is_all_attacks_locked(self, state):
            return []
        return [
            AttackAction(state.turn, self, atk, tgt)
            for atk in self.attacks
            if check_energy(list(atk.cost), list(self.energy))
            for tgt in opponent_active(state)
        ]

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            yield from reduce_attack_action(action, state)


class ASC047MegaFroslassEX(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "ASC"
        self.number = "047"
        self.id = "ASC-047"
        self.name = "Mega Froslass ex"
        self.hp = 310
        self.max_hp = 310
        self.pokemonType = PokemonType.EX
        self.pokemonRule = PokemonRule.NONE
        self.is_mega_ex = True
        self.stage = Stage.STAGE_1
        self.cardType = CardType.WATER
        self.retreat = [CardType.COLORLESS]
        self.weakness = [CardType.METAL]
        self.resistance = []
        self.prize = 3
        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Snorunt"]
        self.evolved = []
        self.attacks = [
            Attack({"name": "Resentful Refrain", "damage": 50, "cost": [CardType.WATER], "text": "50 damage for each card in your opponent's hand."}),
            Attack({"name": "Absolute Snow", "damage": 150, "cost": [CardType.WATER, CardType.COLORLESS, CardType.COLORLESS], "text": "Your opponent's Active Pokemon is now Asleep."}),
        ]

    def get_actions(self, state):
        if self.position != PokemonPosition.ACTIVE or _is_all_attacks_locked(self, state):
            return []
        return [
            AttackAction(state.turn, self, atk, tgt)
            for atk in self.attacks
            if check_energy(list(atk.cost), list(self.energy))
            for tgt in opponent_active(state)
        ]

    def reduce_action(self, action, state):
        if isinstance(action, EvolvePokemonAction):
            ptcg_reducer.reduce_evolve_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            yield from execute_mega_water_attack(self, action.attack, action.target, state)


class POR020Staryu(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "POR"
        self.number = "020"
        self.id = "POR-020"
        self.name = "Staryu"
        self.hp = 70
        self.max_hp = 70
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.WATER
        self.retreat = [CardType.COLORLESS]
        self.weakness = [CardType.LIGHTNING]
        self.resistance = []
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.attacks = [Attack({"name": "Water Gun", "damage": 20, "cost": [CardType.WATER], "text": ""})]

    def get_actions(self, state):
        if self.position != PokemonPosition.ACTIVE or _is_all_attacks_locked(self, state):
            return []
        return [
            AttackAction(state.turn, self, atk, tgt)
            for atk in self.attacks
            if check_energy(list(atk.cost), list(self.energy))
            for tgt in opponent_active(state)
        ]

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            yield from reduce_attack_action(action, state)


class POR021MegaStarmieEX(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "POR"
        self.number = "021"
        self.id = "POR-021"
        self.name = "Mega Starmie ex"
        self.hp = 330
        self.max_hp = 330
        self.pokemonType = PokemonType.EX
        self.pokemonRule = PokemonRule.NONE
        self.is_mega_ex = True
        self.stage = Stage.STAGE_1
        self.cardType = CardType.WATER
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.LIGHTNING]
        self.resistance = []
        self.prize = 3
        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Staryu"]
        self.evolved = []
        self.attacks = [
            Attack({"name": "Jetting Blow", "damage": 120, "cost": [CardType.WATER], "text": "Also does 50 damage to 1 of opponent's Benched Pokemon (no W/R)."}),
            Attack({"name": "Nebula Beam", "damage": 210, "cost": [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS], "text": "Ignores W/R and effects on opponent's Active Pokemon."}),
        ]

    def get_actions(self, state):
        if self.position != PokemonPosition.ACTIVE or _is_all_attacks_locked(self, state):
            return []
        return [
            AttackAction(state.turn, self, atk, tgt)
            for atk in self.attacks
            if check_energy(list(atk.cost), list(self.energy))
            for tgt in opponent_active(state)
        ]

    def reduce_action(self, action, state):
        if isinstance(action, EvolvePokemonAction):
            ptcg_reducer.reduce_evolve_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            yield from execute_mega_water_attack(self, action.attack, action.target, state)


class TEF160Salvatore(SupporterCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TEF"
        self.number = "160"
        self.id = "TEF-160"
        self.name = "Salvatore"
        self.cardType = CardType.NONE
        self.text = "Search your deck for an Evolution Pokemon with no Abilities that evolves from 1 of your Pokemon and evolve it (even on Turn 1 or the turn it was played)."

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

        board_mons = current_all_pokemon(state)
        board_names = {m.name for m in board_mons}
        evos = [
            c
            for c in player.left
            if isinstance(c, PokemonCard)
            and c.stage != Stage.BASIC
            and not getattr(c, "ability", None)
            and any(ef in board_names for ef in getattr(c, "evolveFrom", []))
        ]
        if evos:
            e_spec = choose_card_actions(
                player.id,
                player.id,
                0,
                1,
                evos,
                tips="Salvatore: Choose up to 1 ability-less Evolution Pokemon from your deck.",
                source=self,
            )
            chosen = yield from reduce_choose_card_actions(e_spec, state)
            if chosen and chosen[0] in player.left:
                evo = chosen[0]
                valid_targets = [m for m in board_mons if m.name in getattr(evo, "evolveFrom", [])]
                if valid_targets:
                    t_spec = choose_card_actions(
                        player.id,
                        player.id,
                        1,
                        1,
                        valid_targets,
                        indexed=True,
                        tips=f"Salvatore: Choose a Pokemon to evolve into {evo.name}.",
                        source=self,
                    )
                    tgt = (yield from reduce_choose_card_actions(t_spec, state))[0]
                    ptcg_utils.move_cards(evo, (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
                    ptcg_reducer.reduce_evolve_pokemon_action(EvolvePokemonAction(player.id, evo, tgt), state)
        shuffle_cards(player.left, state)


class TWM157Lucian(SupporterCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TWM"
        self.number = "157"
        self.id = "TWM-157"
        self.name = "Lucian"
        self.cardType = CardType.NONE
        self.text = "Each player shuffles their hand onto the bottom of their deck, then flips a coin (Heads: draw 6, Tails: draw 3)."

    def get_actions(self, state):
        player = current_player(state)
        opp = opponent_player(state)
        if not player.supporterPlayedTurn and (len(player.hand) > 1 or len(opp.hand) > 0):
            return [UseSupporterAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseSupporterAction):
            return
        player = current_player(state)
        opp = opponent_player(state)
        player.supporterPlayedTurn = True
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)

        any_moved = False
        for pl in (player, opp):
            if pl.hand:
                cards = list(pl.hand)
                shuffle_cards(cards, state)
                ptcg_utils.move_cards(cards, (pl.id, CardPosition.HAND), (pl.id, CardPosition.LEFT), state)
                any_moved = True
        if any_moved:
            for pl in (player, opp):
                want = 6 if flip_coin(state) == Coin.HEAD else 3
                draw_n = min(want, len(pl.left))
                if draw_n > 0:
                    ptcg_utils.move_cards(pl.left[:draw_n], (pl.id, CardPosition.LEFT), (pl.id, CardPosition.HAND), state)


class POR072EnergySearch(ItemCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "POR"
        self.number = "072"
        self.id = "POR-072"
        self.name = "Energy Search"
        self.cardType = CardType.NONE
        self.text = "Search your deck for a Basic Energy card, reveal it, and put it into your hand. Then, shuffle your deck."

    def get_actions(self, state):
        if len(current_player(state).left) > 0:
            return [UseItemAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseItemAction):
            return
        player = current_player(state)
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        energies = [c for c in player.left if c.superType == SuperType.ENERGY and c.energyType == EnergyType.BASIC]
        if energies:
            p_spec = choose_card_actions(
                player.id,
                player.id,
                0,
                1,
                energies,
                tips="Energy Search: Choose up to 1 Basic Energy card from your deck.",
                source=self,
            )
            chosen = yield from reduce_choose_card_actions(p_spec, state)
            if chosen and chosen[0] in player.left:
                ptcg_utils.move_cards(chosen[0], (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
        shuffle_cards(player.left, state)


class CRI084BubblyWaterEnergy(EnergyCard):
    """Special Energy (CRI 084): provides {W}; attached Water Pokemon recovers from & is immune to Special Conditions."""

    def __init__(self) -> None:
        super().__init__()
        self.set_name = "CRI"
        self.number = "084"
        self.id = "CRI-084"
        self.name = "Bubbly Water Energy"
        self.cardType = CardType.WATER
        self.energyType = EnergyType.SPECIAL
        self.is_bubbly_water_energy = True
        self.provides = [CardType.WATER]
        self.text = "Provides {W}. Attached Water Pokemon recovers from and can't be affected by Special Conditions."

    def get_actions(self, state):
        player = current_player(state)
        if player.energyPlayedTurn or self not in player.hand:
            return []
        return [AttachEnergyAction(state.turn, self, mon) for mon in current_all_pokemon(state)]

    def reduce_action(self, action, state):
        if not isinstance(action, AttachEnergyAction):
            return
        player = current_player(state)
        target = action.target
        target_pos = CardPosition.ACTIVE_ATTACHMENT if target.cardPosition == CardPosition.ACTIVE else CardPosition.BENCH_ATTACHMENT
        target.energy.extend(self.provides)
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, target_pos, target.index), state)
        if getattr(target, "cardType", None) == CardType.WATER:
            if hasattr(target, "specialConditions"):
                target.specialConditions.clear()
            target._is_poisoned = False
        player.energyPlayedTurn = True
