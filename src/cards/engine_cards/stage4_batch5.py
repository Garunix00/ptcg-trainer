from __future__ import annotations

import inspect

import ptcg.core.reducer as ptcg_reducer
import ptcg.utils.utils as ptcg_utils
from ptcg.core.ability import ActiveAbility, InstantAbility, PassiveAbility
from ptcg.core.action import (
    AttachEnergyAction,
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
)
from ptcg.core.enums import (
    AbilityTrigger,
    AbilityType,
    CardPosition,
    CardTag,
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
from src.cards.engine_cards.stage4_batch2 import trigger_powerglass_if_equipped
from src.cards.engine_cards.stage4_batch4 import (
    has_rule_box,
    is_pokemon_ability_suppressed,
)
from src.cards.engine_cards.stage4_nzoroark import (
    _is_all_attacks_locked,
    _set_all_attacks_lock,
)

ACE_SPEC_NAMES: set[str] = {
    "Unfair Stamp",
    "Secret Box",
    "Hero's Cape",
    "Prime Catcher",
    "Precious Trolley",
    "Enriching Energy",
    "Legacy Energy",
    "Master Ball",
    "Maximum Belt",
    "Hyper Aroma",
    "Sparkling Crystal",
    "Neutralization Zone",
    "Brilliant Blender",
    "Max Rod",
    "Neo Upper Energy",
    "Survival Brace",
    "Deluxe Bomb",
    "Energy Search Pro",
    "Scramble Switch",
    "Megaton Blower",
    "Treasure Tracker",
    "Miracle Headset",
    "Grand Tree",
    "Scoop Up Cyclone",
}


def is_ace_spec_card(card: object) -> bool:
    if card is None:
        return False
    if getattr(card, "is_ace_spec", False):
        return True
    if getattr(card, "cardTag", None) == CardTag.ACE_SPEC:
        return True
    return str(getattr(card, "name", "")) in ACE_SPEC_NAMES


def has_battle_cage_in_play(state) -> bool:
    return any(getattr(s, "blocks_bench_damage_counters", False) for s in getattr(state, "stadium", []))


def has_nighttime_mine_in_play(state) -> bool:
    return any(getattr(s, "increases_tera_attack_cost", False) for s in getattr(state, "stadium", []))


def has_active_ace_nullifier(player, state) -> bool:
    for mon in list(player.active) + list(player.bench):
        if not getattr(mon, "has_ace_nullifier", False):
            continue
        if is_pokemon_ability_suppressed(mon, state):
            continue
        if any(isinstance(att, ToolCard) for att in getattr(mon, "attachment", [])):
            return True
    return False


def has_mist_energy(mon: PokemonCard) -> bool:
    return any(
        isinstance(att, EnergyCard) and str(getattr(att, "name", "")) == "Mist Energy"
        for att in getattr(mon, "attachment", [])
    )


def has_hide_n_sneak_active(mon: PokemonCard, state) -> bool:
    return getattr(mon, "has_hide_n_sneak", False) and not is_pokemon_ability_suppressed(mon, state)


def is_damage_counters_blocked(target: PokemonCard, state, from_ability: bool = False) -> bool:
    """True if opponent attack/ability damage counters cannot be placed on target."""
    if has_hide_n_sneak_active(target, state):
        return True
    if not from_ability and has_mist_energy(target):
        return True
    if (
        not from_ability
        and getattr(target, "cardType", None) == CardType.FIGHTING
        and any(getattr(att, "is_rocky_fighting_energy", False) for att in getattr(target, "attachment", []))
    ):
        return True
    if target.position == PokemonPosition.BENCH and has_battle_cage_in_play(state):
        return True
    if not from_ability:
        owner = next(
            (pl for pl in (state.player1, state.player2) if target in pl.active or target in pl.bench),
            None,
        )
        if owner is not None:
            owner_mons = list(owner.active) + list(owner.bench)
            if target.position == PokemonPosition.BENCH and any(
                getattr(m, "has_spherical_shield", False) and not is_pokemon_ability_suppressed(m, state)
                for m in owner_mons
            ):
                return True
            if (
                str(getattr(target, "name", "")).startswith("Team Rocket's ")
                and getattr(target, "stage", None) == Stage.BASIC
                and any(
                    getattr(m, "has_repelling_veil", False) and not is_pokemon_ability_suppressed(m, state)
                    for m in owner_mons
                )
            ):
                return True
    return False


def _rebuild_mon_energy(mon: PokemonCard) -> None:
    rebuilt: list[CardType] = []
    for att in getattr(mon, "attachment", []):
        if isinstance(att, EnergyCard):
            rebuilt.extend(att.provides)
    mon.energy = rebuilt


def sync_ignition_energy(state) -> None:
    """Keep Ignition Energy provides synced ({C}{C}{C} on Evolutions, {C} otherwise)."""
    for pl in (state.player1, state.player2):
        for mon in list(pl.active) + list(pl.bench):
            changed = False
            desired = (
                [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS]
                if getattr(mon, "stage", Stage.BASIC) != Stage.BASIC
                else [CardType.COLORLESS]
            )
            for att in getattr(mon, "attachment", []):
                if getattr(att, "is_ignition_energy", False) and list(att.provides) != desired:
                    att.provides = list(desired)
                    changed = True
            if changed:
                _rebuild_mon_energy(mon)
        for zone in (pl.hand, pl.left, pl.discard, pl.prize):
            for card in zone:
                if getattr(card, "is_ignition_energy", False) and list(card.provides) != [CardType.COLORLESS]:
                    card.provides = [CardType.COLORLESS]


def discard_ignition_energy_for_player(player, state) -> None:
    """Discard any Ignition Energy attached to player's Pokemon at end of their turn."""
    for mon in list(player.active) + list(player.bench):
        igns = [att for att in list(getattr(mon, "attachment", [])) if getattr(att, "is_ignition_energy", False)]
        if not igns:
            continue
        src_pos = (
            CardPosition.ACTIVE_ATTACHMENT
            if mon.cardPosition == CardPosition.ACTIVE
            else CardPosition.BENCH_ATTACHMENT
        )
        for e_card in igns:
            e_card.provides = [CardType.COLORLESS]
            ptcg_utils.move_cards(
                e_card,
                (player.id, src_pos, mon.index),
                (player.id, CardPosition.DISCARD),
                state,
            )
        _rebuild_mon_energy(mon)


def get_net_colorless_cost_delta(mon: PokemonCard, owner, opponent, state) -> int:
    """Net {C} attack cost change from Nighttime Mine (+1 on Tera) and Counter Gain (-1 if behind)."""
    delta = 0
    if has_nighttime_mine_in_play(state) and getattr(mon, "pokemonRule", None) == PokemonRule.TERA:
        delta += 1
    if (
        len(owner.prize) > len(opponent.prize)
        and not ptcg_utils.is_tools_suppressed(state)
        and any(getattr(att, "counter_gain_discount", 0) > 0 for att in getattr(mon, "attachment", []))
    ):
        delta -= 1
    return delta


def apply_colorless_delta(base_cost: list[CardType], delta: int) -> list[CardType]:
    cost = list(base_cost)
    if delta > 0:
        cost.extend([CardType.COLORLESS] * delta)
    elif delta < 0:
        for _ in range(-delta):
            if CardType.COLORLESS in cost:
                cost.remove(CardType.COLORLESS)
            else:
                break
    return cost


def _count_hide_n_sneak_in_discard(player) -> int:
    return sum(1 for c in player.discard if getattr(c, "has_hide_n_sneak", False))


def _place_damage_counters(target: PokemonCard, counters: int, attacker, defender, state, from_ability: bool = False):
    if counters <= 0 or is_damage_counters_blocked(target, state, from_ability=from_ability):
        return
    target.hp = int(target.hp) - (10 * counters)
    if target.hp <= 0:
        if target in defender.bench or target in defender.active:
            yield from _handle_knockout(target, attacker, defender, state)


# =========================================================================
# ALAKAZAM DUDUNSPARCE CARDS
# =========================================================================

class MEG054Abra(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "MEG"
        self.number = "054"
        self.id = "MEG-054"
        self.name = "Abra"
        self.hp = 50
        self.max_hp = 50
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
        self.evolveFrom = []
        self.evolved = []
        self.attacks = [
            Attack(
                {
                    "name": "Teleportation Attack",
                    "damage": 10,
                    "cost": [CardType.PSYCHIC],
                    "text": "Switch this Pokemon with 1 of your Benched Pokemon.",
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
            yield from reduce_attack_action(action, state, auto_end_turn=False)
            if self in player.active and player.bench:
                sw_spec = choose_card_actions(
                    player.id,
                    player.id,
                    1,
                    1,
                    list(player.bench),
                    indexed=True,
                    tips="Teleportation Attack: Choose a Benched Pokemon to switch with Abra.",
                    source=self,
                )
                picked = (yield from reduce_choose_card_actions(sw_spec, state))[0]
                if picked in player.bench and self in player.active:
                    ptcg_utils.switch_pokemon(picked, self, player)
            yield from trigger_powerglass_if_equipped(player.active[0] if player.active else self, player, state)
            ptcg_utils.next_turn(state)


class TWM080Abra(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TWM"
        self.number = "080"
        self.id = "TWM-080"
        self.name = "Abra"
        self.hp = 40
        self.max_hp = 40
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
        self.evolveFrom = []
        self.evolved = []
        self.ability = [
            ActiveAbility(
                {
                    "name": "Teleporter",
                    "abilityType": AbilityType.ACTIVE_ABILITY,
                    "onceUsedPerTurn": False,
                    "text": "Once during your turn, if this Pokemon is in the Active Spot, you may shuffle it and all attached cards into your deck.",
                }
            )
        ]
        self.attacks = [Attack({"name": "Beam", "damage": 10, "cost": [CardType.PSYCHIC], "text": ""})]

    def get_actions(self, state):
        actions = []
        player = current_player(state)
        if self.position == PokemonPosition.ACTIVE:
            if not _is_all_attacks_locked(self, state):
                for atk in self.attacks:
                    if check_energy(list(atk.cost), list(self.energy)):
                        for tgt in opponent_active(state):
                            actions.append(AttackAction(state.turn, self, atk, tgt))
            if player.bench:
                actions.append(UseAbilityAction(state.turn, self, self.ability[0]))
        return actions

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            yield from reduce_attack_action(action, state)
        elif isinstance(action, UseAbilityAction):
            player = current_player(state)
            if self not in player.active or not player.bench:
                return
            sw_spec = choose_card_actions(
                player.id,
                player.id,
                1,
                1,
                list(player.bench),
                indexed=True,
                tips="Teleporter: Choose a Benched Pokemon to promote before shuffling Abra into your deck.",
                source=self,
            )
            replacement = (yield from reduce_choose_card_actions(sw_spec, state))[0]
            # Detach attachments & evolved cards and shuffle everything with Abra into deck
            to_shuffle = [self]
            for att in list(self.attachment):
                if isinstance(att, ToolCard):
                    att.hasAttached = False
                    att.attachedTo = None
                if getattr(att, "is_ignition_energy", False):
                    att.provides = [CardType.COLORLESS]
                to_shuffle.append(att)
            for ev in list(self.evolved):
                to_shuffle.append(ev)
            self.attachment.clear()
            self.energy.clear()
            self.evolved.clear()
            self.hp = int(type(self)().hp)
            self.max_hp = int(type(self)().hp)
            self.position = PokemonPosition.BENCH

            player.active.remove(self)
            player.bench.remove(replacement)
            replacement.position = PokemonPosition.ACTIVE
            replacement.cardPosition = CardPosition.ACTIVE
            replacement.index = 1
            for att in getattr(replacement, "attachment", []):
                att.cardPosition = CardPosition.ACTIVE_ATTACHMENT
                att.index = 1
            player.active.append(replacement)

            for idx, mon in enumerate(player.bench, 1):
                mon.cardPosition = CardPosition.BENCH
                mon.index = idx
                for att in getattr(mon, "attachment", []):
                    att.cardPosition = CardPosition.BENCH_ATTACHMENT
                    att.index = idx

            player.left.extend(to_shuffle)
            shuffle_cards(player.left, state)
            for idx, c in enumerate(player.left, 1):
                c.cardPosition = CardPosition.LEFT
                c.index = idx


class MEG055Kadabra(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "MEG"
        self.number = "055"
        self.id = "MEG-055"
        self.name = "Kadabra"
        self.hp = 80
        self.max_hp = 80
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.STAGE_1
        self.cardType = CardType.PSYCHIC
        self.retreat = [CardType.COLORLESS]
        self.weakness = [CardType.DARK]
        self.resistance = [CardType.FIGHTING]
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Abra"]
        self.evolved = []
        self.ability = [
            InstantAbility(
                {
                    "name": "Psychic Draw",
                    "abilityType": AbilityType.INSTANT_ABILITY,
                    "onceUsedPerTurn": False,
                    "text": "When you play this Pokemon from your hand to evolve 1 of your Pokemon, you may draw 2 cards.",
                }
            )
        ]
        self.attacks = [Attack({"name": "Super Psy Bolt", "damage": 30, "cost": [CardType.PSYCHIC], "text": ""})]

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
            player = current_player(state)
            if not is_pokemon_ability_suppressed(self, state) and player.left:
                draw_n = min(2, len(player.left))
                ptcg_utils.move_cards(
                    player.left[:draw_n],
                    (player.id, CardPosition.LEFT),
                    (player.id, CardPosition.HAND),
                    state,
                )
        elif isinstance(action, AttackAction):
            yield from reduce_attack_action(action, state)


class MEG056Alakazam(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "MEG"
        self.number = "056"
        self.id = "MEG-056"
        self.name = "Alakazam"
        self.hp = 140
        self.max_hp = 140
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.STAGE_2
        self.cardType = CardType.PSYCHIC
        self.retreat = [CardType.COLORLESS]
        self.weakness = [CardType.DARK]
        self.resistance = [CardType.FIGHTING]
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Kadabra"]
        self.evolved = []
        self.ability = [
            InstantAbility(
                {
                    "name": "Psychic Draw",
                    "abilityType": AbilityType.INSTANT_ABILITY,
                    "onceUsedPerTurn": False,
                    "text": "When you play this Pokemon from your hand to evolve 1 of your Pokemon, you may draw 3 cards.",
                }
            )
        ]
        self.attacks = [
            Attack(
                {
                    "name": "Powerful Hand",
                    "damage": 0,
                    "cost": [CardType.PSYCHIC],
                    "text": "Place 2 damage counters on your opponent's Active Pokemon for each card in your hand.",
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
        if isinstance(action, EvolvePokemonAction):
            ptcg_reducer.reduce_evolve_pokemon_action(action, state)
            player = current_player(state)
            if not is_pokemon_ability_suppressed(self, state) and player.left:
                draw_n = min(3, len(player.left))
                ptcg_utils.move_cards(
                    player.left[:draw_n],
                    (player.id, CardPosition.LEFT),
                    (player.id, CardPosition.HAND),
                    state,
                )
        elif isinstance(action, AttackAction):
            player = current_player(state)
            opp = opponent_player(state)
            counters = 2 * len(player.hand)
            if action.target in opp.active:
                yield from _place_damage_counters(action.target, counters, player, opp, state, from_ability=False)
            yield from trigger_powerglass_if_equipped(self, player, state)
            ptcg_utils.next_turn(state)


class JTG120Dunsparce(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "JTG"
        self.number = "120"
        self.id = "JTG-120"
        self.name = "Dunsparce"
        self.hp = 70
        self.max_hp = 70
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.COLORLESS
        self.retreat = [CardType.COLORLESS]
        self.weakness = [CardType.FIGHTING]
        self.resistance = []
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.attacks = [
            Attack({"name": "Trading Places", "damage": 0, "cost": [CardType.COLORLESS], "text": "Switch this Pokemon with 1 of your Benched Pokemon."}),
            Attack({"name": "Ram", "damage": 20, "cost": [CardType.COLORLESS, CardType.COLORLESS], "text": ""}),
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
            if action.attack.name == "Trading Places":
                player = current_player(state)
                if self in player.active and player.bench:
                    sw_spec = choose_card_actions(
                        player.id,
                        player.id,
                        1,
                        1,
                        list(player.bench),
                        indexed=True,
                        tips="Trading Places: Choose a Benched Pokemon to switch with Dunsparce.",
                        source=self,
                    )
                    picked = (yield from reduce_choose_card_actions(sw_spec, state))[0]
                    if picked in player.bench and self in player.active:
                        ptcg_utils.switch_pokemon(picked, self, player)
                yield from trigger_powerglass_if_equipped(player.active[0] if player.active else self, player, state)
                ptcg_utils.next_turn(state)
            else:
                yield from reduce_attack_action(action, state)


class BLK040Elgyem(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "BLK"
        self.number = "040"
        self.id = "BLK-040"
        self.name = "Elgyem"
        self.hp = 60
        self.max_hp = 60
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.PSYCHIC
        self.retreat = [CardType.COLORLESS]
        self.weakness = []
        self.resistance = []
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.attacks = [
            Attack({"name": "Slight Shift", "damage": 0, "cost": [CardType.PSYCHIC], "text": "Move an Energy from 1 of your opponent's Pokemon to another of their Pokemon."}),
            Attack({"name": "Beam", "damage": 40, "cost": [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS], "text": ""}),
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
            if action.attack.name == "Slight Shift":
                player = current_player(state)
                opp = opponent_player(state)
                opp_mons = list(opp.active) + list(opp.bench)
                sources = [m for m in opp_mons if any(isinstance(a, EnergyCard) for a in m.attachment)]
                if len(opp_mons) >= 2 and sources:
                    s_spec = choose_card_actions(
                        player.id,
                        opp.id,
                        1,
                        1,
                        sources,
                        indexed=True,
                        tips="Slight Shift: Choose 1 opponent Pokemon to move an Energy from.",
                        source=self,
                    )
                    src_mon = (yield from reduce_choose_card_actions(s_spec, state))[0]
                    es = [a for a in src_mon.attachment if isinstance(a, EnergyCard)]
                    e_spec = choose_card_actions(
                        player.id,
                        opp.id,
                        1,
                        1,
                        es,
                        indexed=True,
                        tips="Slight Shift: Choose 1 Energy to move.",
                        source=self,
                    )
                    e_card = (yield from reduce_choose_card_actions(e_spec, state))[0]
                    dests = [m for m in opp_mons if m is not src_mon]
                    d_spec = choose_card_actions(
                        player.id,
                        opp.id,
                        1,
                        1,
                        dests,
                        indexed=True,
                        tips="Slight Shift: Choose another opponent Pokemon to move the Energy to.",
                        source=self,
                    )
                    dst_mon = (yield from reduce_choose_card_actions(d_spec, state))[0]
                    src_pos = CardPosition.ACTIVE_ATTACHMENT if src_mon.cardPosition == CardPosition.ACTIVE else CardPosition.BENCH_ATTACHMENT
                    dst_pos = CardPosition.ACTIVE_ATTACHMENT if dst_mon.cardPosition == CardPosition.ACTIVE else CardPosition.BENCH_ATTACHMENT
                    ptcg_utils.move_cards(e_card, (opp.id, src_pos, src_mon.index), (opp.id, dst_pos, dst_mon.index), state)
                    _rebuild_mon_energy(src_mon)
                    _rebuild_mon_energy(dst_mon)
                yield from trigger_powerglass_if_equipped(self, player, state)
                ptcg_utils.next_turn(state)
            else:
                yield from reduce_attack_action(action, state)


class SFA040Genesect(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "SFA"
        self.number = "040"
        self.id = "SFA-040"
        self.name = "Genesect"
        self.hp = 110
        self.max_hp = 110
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.METAL
        self.retreat = [CardType.COLORLESS]
        self.weakness = [CardType.FIRE]
        self.resistance = [CardType.GRASS]
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.has_ace_nullifier = True
        self.ability = [
            PassiveAbility(
                {
                    "name": "ACE Nullifier",
                    "abilityType": AbilityType.PASSIVE_ABILITY,
                    "abilityTrigger": AbilityTrigger.OTHER,
                    "onceUsedPerTurn": False,
                    "text": "If this Pokemon has a Pokemon Tool attached, your opponent can't play any ACE SPEC cards from their hand.",
                }
            )
        ]
        self.attacks = [Attack({"name": "Magnetic Blast", "damage": 100, "cost": [CardType.METAL, CardType.COLORLESS, CardType.COLORLESS], "text": ""})]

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


class DRI168SacredAsh(ItemCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "168"
        self.id = "DRI-168"
        self.name = "Sacred Ash"
        self.cardType = CardType.NONE
        self.text = "Shuffle up to 5 Pokemon from your discard pile into your deck."

    def get_actions(self, state):
        if any(isinstance(c, PokemonCard) for c in current_player(state).discard):
            return [UseItemAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseItemAction):
            return
        player = current_player(state)
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        mons = [c for c in player.discard if isinstance(c, PokemonCard)]
        if mons:
            p_spec = choose_card_actions(
                player.id,
                player.id,
                1,
                min(5, len(mons)),
                mons,
                indexed=True,
                tips="Sacred Ash: Choose up to 5 Pokemon from discard to shuffle into your deck.",
                source=self,
            )
            chosen = yield from reduce_choose_card_actions(p_spec, state)
            for c in chosen:
                if c in player.discard:
                    ptcg_utils.move_cards(c, (player.id, CardPosition.DISCARD), (player.id, CardPosition.LEFT), state)
            shuffle_cards(player.left, state)


class SSP169CounterGain(ToolCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "SSP"
        self.number = "169"
        self.id = "SSP-169"
        self.name = "Counter Gain"
        self.cardType = CardType.NONE
        self.counter_gain_discount = 1
        self.hasAttached = False
        self.attachedTo = None
        self.text = "If you have more Prize cards remaining than your opponent, attacks used by the Pokemon this card is attached to cost {C} less."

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


class ASC197NighttimeMine(StadiumCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "ASC"
        self.number = "197"
        self.id = "ASC-197"
        self.name = "Nighttime Mine"
        self.cardType = CardType.NONE
        self.increases_tera_attack_cost = True
        self.playedFrom = None
        self.text = "Attacks used by each Tera Pokemon in play (both yours and your opponent's) cost {C} more."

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
                res = old_stadium.reduce_action(DiscardStadiumAction(old_stadium.playedFrom, old_stadium), state)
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


class PFL085BattleCage(StadiumCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "PFL"
        self.number = "085"
        self.id = "PFL-085"
        self.name = "Battle Cage"
        self.cardType = CardType.NONE
        self.blocks_bench_damage_counters = True
        self.playedFrom = None
        self.text = "Prevent all damage counters from being placed on Benched Pokemon (both yours and your opponent's) by effects of attacks and Abilities from the opponent's Pokemon."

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
                res = old_stadium.reduce_action(DiscardStadiumAction(old_stadium.playedFrom, old_stadium), state)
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


class SSP191EnrichingEnergy(EnergyCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "SSP"
        self.number = "191"
        self.id = "SSP-191"
        self.name = "Enriching Energy"
        self.cardType = CardType.COLORLESS
        self.energyType = EnergyType.SPECIAL
        self.cardTag = CardTag.ACE_SPEC
        self.is_ace_spec = True
        self.provides = [CardType.COLORLESS]
        self.text = "Provides {C}. When you attach this card from your hand to a Pokemon, draw 4 cards."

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
        draw_n = min(4, len(player.left))
        if draw_n > 0:
            ptcg_utils.move_cards(
                player.left[:draw_n],
                (player.id, CardPosition.LEFT),
                (player.id, CardPosition.HAND),
                state,
            )


# =========================================================================
# TALONFLAME DUSKNOIR CARDS & OVERRIDES
# =========================================================================

class TWM141BloodmoonUrsalunaEXFixed(PokemonCard):
    """Fixed Bloodmoon Ursaluna ex (TWM 141): clears lock on bench/turn & respects Watchtower / Iron Thorns."""

    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TWM"
        self.number = "141"
        self.id = "TWM-141"
        self.name = "Bloodmoon Ursaluna ex"
        self.hp = 260
        self.max_hp = 260
        self.pokemonType = PokemonType.EX
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.COLORLESS
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.FIGHTING]
        self.resistance = []
        self.prize = 2
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.ability = [
            PassiveAbility(
                {
                    "name": "Seasoned Skill",
                    "abilityType": AbilityType.PASSIVE_ABILITY,
                    "abilityTrigger": AbilityTrigger.OTHER,
                    "onceUsedPerTurn": False,
                    "text": "Blood Moon attacks used by this Pokemon cost {C} less for each Prize card your opponent has taken.",
                }
            )
        ]
        self.attacks = [
            Attack(
                {
                    "name": "Blood Moon",
                    "damage": 240,
                    "cost": [CardType.COLORLESS] * 5,
                    "text": "During your next turn, this Pokemon can't attack.",
                }
            )
        ]

    def _effective_blood_moon_cost(self, state) -> list[CardType]:
        base_cost = list(self.attacks[0].cost)
        if is_pokemon_ability_suppressed(self, state):
            return base_cost
        prizes_taken = max(0, 6 - len(opponent_player(state).prize))
        for _ in range(prizes_taken):
            if CardType.COLORLESS not in base_cost:
                break
            base_cost.remove(CardType.COLORLESS)
        return base_cost

    def get_actions(self, state):
        if self.position != PokemonPosition.ACTIVE or _is_all_attacks_locked(self, state):
            return []
        eff_cost = self._effective_blood_moon_cost(state)
        if check_energy(eff_cost, list(self.energy)):
            return [AttackAction(state.turn, self, self.attacks[0], tgt) for tgt in opponent_active(state)]
        return []

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            player = current_player(state)
            yield from reduce_attack_action(action, state, auto_end_turn=False)
            yield from trigger_powerglass_if_equipped(self, player, state)
            ptcg_utils.next_turn(state)
            if self in player.active:
                _set_all_attacks_lock(self, state)


class SSP175DuskBall(ItemCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "SSP"
        self.number = "175"
        self.id = "SSP-175"
        self.name = "Dusk Ball"
        self.cardType = CardType.NONE
        self.text = "Look at the bottom 7 cards of your deck. You may reveal a Pokemon you find there and put it into your hand. Shuffle the other cards back into your deck."

    def get_actions(self, state):
        if len(current_player(state).left) > 0:
            return [UseItemAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseItemAction):
            return
        player = current_player(state)
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        bottom7 = player.left[max(0, len(player.left) - 7):]
        mons = [c for c in bottom7 if isinstance(c, PokemonCard)]
        if mons:
            p_spec = choose_card_actions(
                player.id,
                player.id,
                0,
                1,
                mons,
                tips="Dusk Ball: Choose up to 1 Pokemon from the bottom 7 cards of your deck.",
                source=self,
            )
            chosen = yield from reduce_choose_card_actions(p_spec, state)
            if chosen and chosen[0] in player.left:
                ptcg_utils.move_cards(chosen[0], (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
        shuffle_cards(player.left, state)


class TEF157PrimeCatcherFixed(ItemCard):
    """Fixed Prime Catcher: playable even if your Bench is empty; clears attack locks via switch_pokemon."""

    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TEF"
        self.number = "157"
        self.id = "TEF-157"
        self.name = "Prime Catcher"
        self.cardType = CardType.NONE
        self.cardTag = CardTag.ACE_SPEC
        self.is_ace_spec = True
        self.text = "Switch in 1 of your opponent's Benched Pokemon to the Active Spot. If you do, switch your Active Pokemon with 1 of your Benched Pokemon."

    def get_actions(self, state):
        if opponent_player(state).bench:
            return [UseItemAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseItemAction):
            return
        player = current_player(state)
        opp = opponent_player(state)
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        if not opp.bench or not opp.active:
            return
        o_spec = choose_card_actions(
            player.id,
            opp.id,
            1,
            1,
            list(opp.bench),
            indexed=True,
            tips="Prime Catcher: Choose 1 opponent Benched Pokemon to switch to Active.",
            source=self,
        )
        o_tgt = (yield from reduce_choose_card_actions(o_spec, state))[0]
        if o_tgt in opp.bench and opp.active:
            ptcg_utils.switch_pokemon(o_tgt, opp.active[0], opp)
        if player.bench and player.active:
            p_spec = choose_card_actions(
                player.id,
                player.id,
                1,
                1,
                list(player.bench),
                indexed=True,
                tips="Prime Catcher: Choose 1 of your Benched Pokemon to switch to Active.",
                source=self,
            )
            p_tgt = (yield from reduce_choose_card_actions(p_spec, state))[0]
            if p_tgt in player.bench and player.active:
                ptcg_utils.switch_pokemon(p_tgt, player.active[0], player)


class WHT086IgnitionEnergy(EnergyCard):
    """Special Energy (WHT 086): {C} on Basic, {C}{C}{C} on Evolution, discarded at end of turn."""

    def __init__(self) -> None:
        super().__init__()
        self.set_name = "WHT"
        self.number = "086"
        self.id = "WHT-086"
        self.name = "Ignition Energy"
        self.cardType = CardType.COLORLESS
        self.energyType = EnergyType.SPECIAL
        self.is_ignition_energy = True
        self.discard_at_end_of_turn = True
        self.provides = [CardType.COLORLESS]
        self.text = "Discard at the end of your turn. Provides {C} ({C}{C}{C} on Evolution Pokemon)."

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
            [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS]
            if getattr(target, "stage", Stage.BASIC) != Stage.BASIC
            else [CardType.COLORLESS]
        )
        target_pos = CardPosition.ACTIVE_ATTACHMENT if target.cardPosition == CardPosition.ACTIVE else CardPosition.BENCH_ATTACHMENT
        target.energy.extend(self.provides)
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, target_pos, target.index), state)
        player.energyPlayedTurn = True


# =========================================================================
# HIDE 'N' SNEAK (DHELMISE) CARDS
# =========================================================================

class PBL005Poltchageist(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "PBL"
        self.number = "005"
        self.id = "PBL-005"
        self.name = "Poltchageist"
        self.hp = 30
        self.max_hp = 30
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.GRASS
        self.retreat = []
        self.weakness = [CardType.FIRE]
        self.resistance = []
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.has_hide_n_sneak = True
        self.ability = [
            PassiveAbility(
                {
                    "name": "Hide 'n' Sneak",
                    "abilityType": AbilityType.PASSIVE_ABILITY,
                    "abilityTrigger": AbilityTrigger.ATTACKED,
                    "onceUsedPerTurn": False,
                    "text": "Prevent all effects of your opponent's Pokemon's attacks and Abilities done to this Pokemon.",
                }
            )
        ]
        self.attacks = [Attack({"name": "Furtive Drop", "damage": 0, "cost": [CardType.COLORLESS], "text": "Place 1 damage counter on your opponent's Active Pokemon."})]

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
            opp = opponent_player(state)
            if action.target in opp.active:
                yield from _place_damage_counters(action.target, 1, player, opp, state, from_ability=False)
            yield from trigger_powerglass_if_equipped(self, player, state)
            ptcg_utils.next_turn(state)


class PBL006Sinistcha(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "PBL"
        self.number = "006"
        self.id = "PBL-006"
        self.name = "Sinistcha"
        self.hp = 60
        self.max_hp = 60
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
        self.evolveFrom = ["Poltchageist"]
        self.evolved = []
        self.has_hide_n_sneak = True
        self.ability = [
            PassiveAbility(
                {
                    "name": "Hide 'n' Sneak",
                    "abilityType": AbilityType.PASSIVE_ABILITY,
                    "abilityTrigger": AbilityTrigger.ATTACKED,
                    "onceUsedPerTurn": False,
                    "text": "Prevent all effects of your opponent's Pokemon's attacks and Abilities done to this Pokemon.",
                }
            )
        ]
        self.attacks = [
            Attack(
                {
                    "name": "Matcha Spin",
                    "damage": 0,
                    "cost": [CardType.COLORLESS],
                    "text": "If you have 6 or more Pokemon that have the Hide 'n' Sneak Ability in your discard pile, place 4 damage counters on each of your opponent's Pokemon.",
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
        if isinstance(action, EvolvePokemonAction):
            ptcg_reducer.reduce_evolve_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            player = current_player(state)
            opp = opponent_player(state)
            if _count_hide_n_sneak_in_discard(player) >= 6:
                for tgt in list(opp.bench):
                    if tgt in opp.bench:
                        yield from _place_damage_counters(tgt, 4, player, opp, state, from_ability=False)
                for tgt in list(opp.active):
                    if tgt in opp.active:
                        yield from _place_damage_counters(tgt, 4, player, opp, state, from_ability=False)
            yield from trigger_powerglass_if_equipped(self, player, state)
            ptcg_utils.next_turn(state)


class PBL039Dhelmise(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "PBL"
        self.number = "039"
        self.id = "PBL-039"
        self.name = "Dhelmise"
        self.hp = 140
        self.max_hp = 140
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.PSYCHIC
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.DARK]
        self.resistance = [CardType.FIGHTING]
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.attacks = [
            Attack(
                {
                    "name": "Vengeful Anchor",
                    "damage": 30,
                    "cost": [CardType.PSYCHIC],
                    "text": "If you have 4 or more Pokemon that have the Hide 'n' Sneak Ability in your discard pile, this attack does 140 more damage.",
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
            dmg = 170 if _count_hide_n_sneak_in_discard(player) >= 4 else 30
            dyn = Attack({"name": "Vengeful Anchor", "damage": dmg, "cost": list(action.attack.cost), "text": action.attack.text})
            yield from reduce_attack_action(AttackAction(state.turn, self, dyn, action.target), state)


class PBL033Shuppet(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "PBL"
        self.number = "033"
        self.id = "PBL-033"
        self.name = "Shuppet"
        self.hp = 50
        self.max_hp = 50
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
        self.evolveFrom = []
        self.evolved = []
        self.has_hide_n_sneak = True
        self.ability = [
            PassiveAbility(
                {
                    "name": "Hide 'n' Sneak",
                    "abilityType": AbilityType.PASSIVE_ABILITY,
                    "abilityTrigger": AbilityTrigger.ATTACKED,
                    "onceUsedPerTurn": False,
                    "text": "Prevent all effects of your opponent's Pokemon's attacks and Abilities done to this Pokemon.",
                }
            )
        ]
        self.attacks = [Attack({"name": "Hang Down", "damage": 10, "cost": [CardType.PSYCHIC], "text": ""})]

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


class PBL034Banette(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "PBL"
        self.number = "034"
        self.id = "PBL-034"
        self.name = "Banette"
        self.hp = 80
        self.max_hp = 80
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.STAGE_1
        self.cardType = CardType.PSYCHIC
        self.retreat = [CardType.COLORLESS]
        self.weakness = [CardType.DARK]
        self.resistance = [CardType.FIGHTING]
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Shuppet"]
        self.evolved = []
        self.has_hide_n_sneak = True
        self.ability = [
            PassiveAbility(
                {
                    "name": "Hide 'n' Sneak",
                    "abilityType": AbilityType.PASSIVE_ABILITY,
                    "abilityTrigger": AbilityTrigger.ATTACKED,
                    "onceUsedPerTurn": False,
                    "text": "Prevent all effects of your opponent's Pokemon's attacks and Abilities done to this Pokemon.",
                }
            )
        ]
        self.attacks = [
            Attack(
                {
                    "name": "Puppet Pull",
                    "damage": 80,
                    "cost": [CardType.PSYCHIC],
                    "text": "You may search your deck for a card and put it into your hand. Then, shuffle your deck.",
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
        if isinstance(action, EvolvePokemonAction):
            ptcg_reducer.reduce_evolve_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            player = current_player(state)
            yield from reduce_attack_action(action, state, auto_end_turn=False)
            if player.left:
                p_spec = choose_card_actions(
                    player.id,
                    player.id,
                    0,
                    1,
                    list(player.left),
                    tips="Puppet Pull: Search your deck for up to 1 card to put into your hand.",
                    source=self,
                )
                chosen = yield from reduce_choose_card_actions(p_spec, state)
                if chosen and chosen[0] in player.left:
                    ptcg_utils.move_cards(chosen[0], (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
                shuffle_cards(player.left, state)
            yield from trigger_powerglass_if_equipped(self, player, state)
            ptcg_utils.next_turn(state)


class JTG121DudunsparceEX(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "JTG"
        self.number = "121"
        self.id = "JTG-121"
        self.name = "Dudunsparce ex"
        self.hp = 270
        self.max_hp = 270
        self.pokemonType = PokemonType.EX
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.STAGE_1
        self.cardType = CardType.COLORLESS
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.FIGHTING]
        self.resistance = []
        self.prize = 2
        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Dunsparce"]
        self.evolved = []
        self.attacks = [
            Attack({"name": "Tenacious Tail", "damage": 60, "cost": [CardType.COLORLESS], "text": "60 damage for each of your opponent's Pokemon ex in play."}),
            Attack({"name": "Destructive Drill", "damage": 150, "cost": [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS], "text": "This attack's damage isn't affected by any effects on your opponent's Active Pokemon."}),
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
            if action.attack.name == "Tenacious Tail":
                opp = opponent_player(state)
                ex_cnt = sum(
                    1
                    for m in list(opp.active) + list(opp.bench)
                    if getattr(m, "pokemonType", None) == PokemonType.EX
                )
                dyn = Attack({"name": "Tenacious Tail", "damage": 60 * ex_cnt, "cost": list(action.attack.cost), "text": action.attack.text})
                yield from reduce_attack_action(AttackAction(state.turn, self, dyn, action.target), state)
            else:
                yield from reduce_attack_action(action, state)


class TEF147ExplorersGuidance(SupporterCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TEF"
        self.number = "147"
        self.id = "TEF-147"
        self.name = "Explorer's Guidance"
        self.cardType = CardType.NONE
        self.text = "Look at the top 6 cards of your deck and put 2 of them into your hand. Discard the other cards."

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
        top6 = list(player.left[: min(6, len(player.left))])
        if not top6:
            return
        pick_n = min(2, len(top6))
        p_spec = choose_card_actions(
            player.id,
            player.id,
            pick_n,
            pick_n,
            top6,
            indexed=True,
            tips=f"Explorer's Guidance: Choose {pick_n} card(s) to put into your hand (discard the rest).",
            source=self,
        )
        chosen = yield from reduce_choose_card_actions(p_spec, state)
        chosen_ids = {id(c) for c in chosen}
        for c in top6:
            if c not in player.left:
                continue
            dst = CardPosition.HAND if id(c) in chosen_ids else CardPosition.DISCARD
            ptcg_utils.move_cards(c, (player.id, CardPosition.LEFT), (player.id, dst), state)


class PBL078Gwynn(SupporterCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "PBL"
        self.number = "078"
        self.id = "PBL-078"
        self.name = "Gwynn"
        self.cardType = CardType.NONE
        self.text = "Discard up to 2 Pokemon without a Rule Box from your hand, and draw 3 cards for each card you discarded in this way."

    @staticmethod
    def _eligible_in_hand(player) -> list[PokemonCard]:
        return [c for c in player.hand if isinstance(c, PokemonCard) and not has_rule_box(c)]

    def get_actions(self, state):
        player = current_player(state)
        if not player.supporterPlayedTurn and self._eligible_in_hand(player):
            return [UseSupporterAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseSupporterAction):
            return
        player = current_player(state)
        player.supporterPlayedTurn = True
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        cands = self._eligible_in_hand(player)
        if not cands:
            return
        p_spec = choose_card_actions(
            player.id,
            player.id,
            1,
            min(2, len(cands)),
            cands,
            indexed=True,
            tips="Gwynn: Choose 1 or 2 non-Rule-Box Pokemon to discard (draw 3 cards per discard).",
            source=self,
        )
        chosen = yield from reduce_choose_card_actions(p_spec, state)
        discarded = 0
        for c in chosen:
            if c in player.hand:
                ptcg_utils.move_cards(c, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
                discarded += 1
        draw_n = min(3 * discarded, len(player.left))
        if draw_n > 0:
            ptcg_utils.move_cards(
                player.left[:draw_n],
                (player.id, CardPosition.LEFT),
                (player.id, CardPosition.HAND),
                state,
            )


class TWM167LegacyEnergy(EnergyCard):
    """Special Energy ACE SPEC (TWM 167): provides 1 Energy of any type; -1 Prize once per game on KO."""

    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TWM"
        self.number = "167"
        self.id = "TWM-167"
        self.name = "Legacy Energy"
        self.cardType = CardType.COLORLESS
        self.energyType = EnergyType.SPECIAL
        self.cardTag = CardTag.ACE_SPEC
        self.is_ace_spec = True
        self.reduces_legacy_prizes = 1
        self.provides = [CardType.ANY]
        self.text = "Provides 1 Energy of any type. If KO'd by opponent's attack damage, they take 1 fewer Prize (once per game)."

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
