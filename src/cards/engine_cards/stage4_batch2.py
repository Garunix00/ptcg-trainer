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
    discard_card,
    discard_pokemon,
    flip_coin,
    opponent_active,
    opponent_player,
    shuffle_cards,
)
from src.cards.engine_cards.stage4_nzoroark import (
    _is_all_attacks_locked,
    _set_all_attacks_lock,
)


def has_tera_in_play(player) -> bool:
    return any(
        getattr(m, "pokemonRule", None) == PokemonRule.TERA
        for m in list(player.active) + list(player.bench)
    )


def has_area_zero_in_play(state) -> bool:
    return any(getattr(s, "expands_tera_bench", False) for s in getattr(state, "stadium", []))


def sync_area_zero_bench_sizes(state) -> None:
    az = has_area_zero_in_play(state)
    for pl in (state.player1, state.player2):
        pl.benchSize = 8 if (az and has_tera_in_play(pl)) else 5


def enforce_bench_limit_for_player(player, state):
    """If player's Bench exceeds player.benchSize, prompt them to discard down to benchSize."""
    limit = int(getattr(player, "benchSize", 5))
    excess = len(player.bench) - limit
    if excess <= 0:
        return
    saved_turn = state.turn
    state.turn = player.id
    try:
        pick_spec = choose_card_actions(
            player.id,
            player.id,
            excess,
            excess,
            list(player.bench),
            indexed=True,
            tips=f"Area Zero Underdepths: Choose {excess} Benched Pokemon to discard until you have {limit}.",
        )
        chosen = yield from reduce_choose_card_actions(pick_spec, state)
        for mon in chosen:
            if mon in player.bench:
                discard_pokemon(player, mon)
    finally:
        state.turn = saved_turn


def _is_bench_protected_from_attack_damage(target: PokemonCard, defender_player) -> bool:
    if target.position != PokemonPosition.BENCH:
        return False
    if getattr(target, "pokemonRule", None) == PokemonRule.TERA:
        return True
    has_shaymin = any(
        getattr(m, "name", "") == "Shaymin"
        for m in list(defender_player.active) + list(defender_player.bench)
    )
    if has_shaymin and target.pokemonType == PokemonType.NORMAL and target.pokemonRule == PokemonRule.NONE:
        return True
    has_rabsca = any(
        getattr(m, "has_spherical_shield", False)
        for m in list(defender_player.active) + list(defender_player.bench)
    )
    if has_rabsca:
        return True
    return False


def _discard_all_energy_with_boomerang(attacker: PokemonCard, player, state) -> list[EnergyCard]:
    """Discard all Energy from attacker; return any Boomerang Energy cards to re-attach after attack."""
    attached_e = [c for c in list(attacker.attachment) if isinstance(c, EnergyCard)]
    boomerangs: list[EnergyCard] = []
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
        if getattr(e_card, "returns_on_attack_discard", False):
            boomerangs.append(e_card)
    attacker.energy.clear()
    return boomerangs


def _reattach_boomerangs(boomerangs: list[EnergyCard], attacker: PokemonCard, player, state) -> None:
    if not boomerangs:
        return
    if attacker not in player.active and attacker not in player.bench:
        return
    dst_pos = (
        CardPosition.ACTIVE_ATTACHMENT
        if attacker.cardPosition == CardPosition.ACTIVE
        else CardPosition.BENCH_ATTACHMENT
    )
    for b_card in boomerangs:
        if b_card in player.discard:
            attacker.energy.extend(b_card.provides)
            ptcg_utils.move_cards(
                b_card,
                (player.id, CardPosition.DISCARD),
                (player.id, dst_pos, attacker.index),
                state,
            )


def trigger_powerglass_if_equipped(attacker: PokemonCard, player, state):
    """Powerglass: After attacking, if attached to Active, may attach 1 Basic Energy from discard."""
    if attacker not in player.active or ptcg_utils.is_tools_suppressed(state):
        return
    has_pg = any(getattr(att, "recharges_basic_energy", False) for att in getattr(attacker, "attachment", []))
    if not has_pg:
        return
    basic_e = [
        c
        for c in player.discard
        if c.superType == SuperType.ENERGY and c.energyType == EnergyType.BASIC
    ]
    if not basic_e:
        return
    pick_spec = choose_card_actions(
        player.id,
        player.id,
        0,
        1,
        basic_e,
        indexed=True,
        tips="Powerglass: You may attach 1 Basic Energy from your discard pile to your Active Pokemon.",
        source=attacker,
    )
    chosen = yield from reduce_choose_card_actions(pick_spec, state)
    if chosen and chosen[0] in player.discard and attacker in player.active:
        e_card = chosen[0]
        attacker.energy.extend(e_card.provides)
        ptcg_utils.move_cards(
            e_card,
            (player.id, CardPosition.DISCARD),
            (player.id, CardPosition.ACTIVE_ATTACHMENT, attacker.index),
            state,
        )


class _CopiedAttackChoice(Card):
    """Virtual choice token for Slowking's Seek Inspiration attack selection."""

    def __init__(self, source_mon: PokemonCard, attack: Attack) -> None:
        super().__init__()
        self.source_mon = source_mon
        self.copied_attack = attack
        self.id = f"COPY-{source_mon.id}-{attack.name}"
        self.name = f"{source_mon.name}: {attack.name} ({attack.damage} dmg)"

    def get_actions(self, state):
        return []

    def reduce_action(self, action, state):
        return None


def _execute_copied_attack(attacker: PokemonCard, source_mon: PokemonCard, attack: Attack, target: PokemonCard, state):
    """Execute a copied attack (used by Slowking's Seek Inspiration & Mew ex's Memory Helix)."""
    player = current_player(state)
    opponent = opponent_player(state)
    atk_name = attack.name

    # Kyurem (SFA 47): Trifrost
    if atk_name == "Trifrost":
        boomerangs = _discard_all_energy_with_boomerang(attacker, player, state)
        opp_mons = list(opponent.active) + list(opponent.bench)
        if opp_mons:
            pick_n = min(3, len(opp_mons))
            t_spec = choose_card_actions(
                player.id,
                opponent.id,
                pick_n,
                pick_n,
                opp_mons,
                indexed=True,
                tips=f"Trifrost: Choose {pick_n} of your opponent's Pokemon to deal 110 damage to.",
                source=attacker,
            )
            targets = yield from reduce_choose_card_actions(t_spec, state)
            for tgt in targets:
                if tgt in opponent.active:
                    tmp_atk = Attack({"name": "Trifrost", "damage": 110, "cost": [], "text": ""})
                    yield from reduce_attack_action(
                        AttackAction(state.turn, attacker, tmp_atk, tgt), state, auto_end_turn=False
                    )
                elif tgt in opponent.bench and not _is_bench_protected_from_attack_damage(tgt, opponent):
                    tgt.hp -= 110
            for tgt in [m for m in list(opponent.bench) if m.hp <= 0]:
                if tgt in opponent.bench:
                    yield from _handle_knockout(tgt, player, opponent, state)
        _reattach_boomerangs(boomerangs, attacker, player, state)
        yield from trigger_powerglass_if_equipped(attacker, player, state)
        ptcg_utils.next_turn(state)
        return

    # Zeraora (DRI 78): Thunder Raid
    if atk_name == "Thunder Raid":
        boomerangs = _discard_all_energy_with_boomerang(attacker, player, state)
        ex_bench = [m for m in opponent.bench if getattr(m, "pokemonType", None) == PokemonType.EX]
        if ex_bench:
            t_spec = choose_card_actions(
                player.id,
                opponent.id,
                1,
                1,
                ex_bench,
                indexed=True,
                tips="Thunder Raid: Choose 1 of your opponent's Benched Pokemon ex to deal 210 damage to.",
                source=attacker,
            )
            tgt = (yield from reduce_choose_card_actions(t_spec, state))[0]
            if tgt in opponent.bench and not _is_bench_protected_from_attack_damage(tgt, opponent):
                tgt.hp -= 210
                if tgt.hp <= 0:
                    yield from _handle_knockout(tgt, player, opponent, state)
        _reattach_boomerangs(boomerangs, attacker, player, state)
        yield from trigger_powerglass_if_equipped(attacker, player, state)
        ptcg_utils.next_turn(state)
        return

    # Annihilape (PBL 41): Ghostly Blow (100 + 5 damage counters on 1 opponent Benched Pokemon)
    if atk_name == "Ghostly Blow":
        yield from reduce_attack_action(AttackAction(state.turn, attacker, attack, target), state, auto_end_turn=False)
        if opponent.bench:
            b_spec = choose_card_actions(
                player.id,
                opponent.id,
                1,
                1,
                opponent.bench,
                indexed=True,
                tips="Ghostly Blow: Choose 1 of your opponent's Benched Pokemon to place 5 damage counters on.",
                source=attacker,
            )
            b_tgt = (yield from reduce_choose_card_actions(b_spec, state))[0]
            if b_tgt in opponent.bench:
                from src.cards.engine_cards.stage4_batch5 import is_damage_counters_blocked

                if not is_damage_counters_blocked(b_tgt, state, from_ability=False):
                    b_tgt.hp -= 50
                    if b_tgt.hp <= 0:
                        yield from _handle_knockout(b_tgt, player, opponent, state)
        yield from trigger_powerglass_if_equipped(attacker, player, state)
        ptcg_utils.next_turn(state)
        return

    # Metagross (CRI 61): Bounce Back (60 + opponent switches Active to Bench)
    if atk_name == "Bounce Back":
        yield from reduce_attack_action(AttackAction(state.turn, attacker, attack, target), state, auto_end_turn=False)
        if opponent.active and opponent.bench:
            sw_spec = choose_card_actions(
                opponent.id,
                opponent.id,
                1,
                1,
                opponent.bench,
                indexed=True,
                tips="Bounce Back: Choose a Benched Pokemon to become your new Active Pokemon.",
                source=attacker,
            )
            picked = (yield from reduce_choose_card_actions(sw_spec, state))[0]
            if picked in opponent.bench and opponent.active:
                ptcg_utils.switch_pokemon(picked, opponent.active[0], opponent)
        yield from trigger_powerglass_if_equipped(attacker, player, state)
        ptcg_utils.next_turn(state)
        return

    # Metagross (CRI 61): Metallic Hammer (150, optional discard 3 Metal Energy for +150)
    if atk_name == "Metallic Hammer":
        metal_e = [
            c
            for c in attacker.attachment
            if isinstance(c, EnergyCard) and CardType.METAL in c.provides
        ]
        dmg = 150
        if len(metal_e) >= 3:
            src_pos = (
                CardPosition.ACTIVE_ATTACHMENT
                if attacker.cardPosition == CardPosition.ACTIVE
                else CardPosition.BENCH_ATTACHMENT
            )
            for m_card in metal_e[:3]:
                ptcg_utils.move_cards(
                    m_card,
                    (player.id, src_pos, attacker.index),
                    (player.id, CardPosition.DISCARD),
                    state,
                )
                for et in m_card.provides:
                    if et in attacker.energy:
                        attacker.energy.remove(et)
            dmg = 300
        dyn = Attack({"name": "Metallic Hammer", "damage": dmg, "cost": list(attack.cost), "text": attack.text})
        yield from reduce_attack_action(AttackAction(state.turn, attacker, dyn, target), state)
        return

    # Drapion (POR 52): Hazardous Tail (100, 70 recoil, Paralyze + Poison defender)
    if atk_name == "Hazardous Tail":
        yield from reduce_attack_action(AttackAction(state.turn, attacker, attack, target), state, auto_end_turn=False)
        if target in opponent.active:
            if hasattr(target, "specialConditions"):
                target.specialConditions.add(SpecialCondition.PARALYZED)
                target.specialConditions.add(SpecialCondition.POISONED)
            target._is_poisoned = True
        if attacker in player.active:
            yield from reduce_recoil_damage(attacker, 70, state)
        yield from trigger_powerglass_if_equipped(attacker, player, state)
        ptcg_utils.next_turn(state)
        return

    # Slowpoke (SCR 57): Dangle Tail
    if atk_name == "Dangle Tail":
        mons = [c for c in player.discard if isinstance(c, PokemonCard)]
        if mons:
            p_spec = choose_card_actions(
                player.id,
                player.id,
                1,
                1,
                mons,
                indexed=True,
                tips="Dangle Tail: Choose 1 Pokemon from your discard pile to put into your hand.",
                source=attacker,
            )
            picked = (yield from reduce_choose_card_actions(p_spec, state))[0]
            if picked in player.discard:
                ptcg_utils.move_cards(picked, (player.id, CardPosition.DISCARD), (player.id, CardPosition.HAND), state)
        yield from trigger_powerglass_if_equipped(attacker, player, state)
        ptcg_utils.next_turn(state)
        return

    # Lillie's Clefairy ex: Full Moon Rondo (when copied by Mew ex)
    if atk_name == "Full Moon Rondo":
        bench_total = len(player.bench) + len(opponent.bench)
        dyn = Attack({"name": atk_name, "damage": 20 + 20 * bench_total, "cost": list(attack.cost), "text": attack.text})
        yield from reduce_attack_action(AttackAction(state.turn, attacker, dyn, target), state)
        return

    # Mega Kangaskhan ex: Rapid-Fire Combo (when copied by Mew ex)
    if atk_name == "Rapid-Fire Combo":
        heads = 0
        while flip_coin(state) == Coin.HEAD:
            heads += 1
        dyn = Attack({"name": atk_name, "damage": 200 + 50 * heads, "cost": list(attack.cost), "text": attack.text})
        yield from reduce_attack_action(AttackAction(state.turn, attacker, dyn, target), state)
        return

    # Slowking: Seek Inspiration (when copied by Mew ex!)
    if atk_name == "Seek Inspiration":
        yield from _resolve_seek_inspiration(attacker, target, state)
        return

    # Mega Froslass ex / Mega Starmie ex copied attacks (Mew ex Memory Helix)
    if atk_name in ("Resentful Refrain", "Absolute Snow", "Jetting Blow", "Nebula Beam"):
        from src.cards.engine_cards.stage4_batch7 import execute_mega_water_attack

        yield from execute_mega_water_attack(attacker, attack, target, state)
        return

    # Fallback: straight attack damage
    yield from reduce_attack_action(AttackAction(state.turn, attacker, attack, target), state)


def _resolve_seek_inspiration(attacker: PokemonCard, target: PokemonCard, state):
    player = current_player(state)
    if not player.left:
        yield from trigger_powerglass_if_equipped(attacker, player, state)
        ptcg_utils.next_turn(state)
        return

    top_card = player.left[0]
    ptcg_utils.move_cards(top_card, (player.id, CardPosition.LEFT), (player.id, CardPosition.DISCARD), state)
    is_no_rule_box_mon = (
        isinstance(top_card, PokemonCard)
        and getattr(top_card, "pokemonType", None) == PokemonType.NORMAL
        and getattr(top_card, "pokemonRule", None) == PokemonRule.NONE
        and bool(getattr(top_card, "attacks", None))
    )
    if not is_no_rule_box_mon:
        yield from trigger_powerglass_if_equipped(attacker, player, state)
        ptcg_utils.next_turn(state)
        return

    options = [_CopiedAttackChoice(top_card, atk) for atk in top_card.attacks if atk.name != "Seek Inspiration"]
    if not options:
        yield from trigger_powerglass_if_equipped(attacker, player, state)
        ptcg_utils.next_turn(state)
        return

    if len(options) == 1:
        picked = options[0]
    else:
        a_spec = choose_card_actions(
            player.id,
            player.id,
            1,
            1,
            options,
            indexed=False,
            tips=f"Seek Inspiration: Discarded {top_card.name}. Choose 1 attack to use.",
            source=attacker,
        )
        picked = (yield from reduce_choose_card_actions(a_spec, state))[0]
    yield from _execute_copied_attack(attacker, top_card, picked.copied_attack, target, state)


# =========================================================================
# AUDITED ENGINE OVERRIDES (3 cards)
# =========================================================================

class JTG056LilliesClefairyEXFixed(PokemonCard):
    """Real Lillie's Clefairy ex (JTG 056): 190 HP, Fairy Zone, Full Moon Rondo."""

    def __init__(self) -> None:
        super().__init__()
        self.set_name = "JTG"
        self.number = "056"
        self.id = "JTG-056"
        self.name = "Lillie's Clefairy ex"
        self.hp = 190
        self.max_hp = 190
        self.pokemonType = PokemonType.EX
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.PSYCHIC
        self.retreat = [CardType.COLORLESS]
        self.weakness = [CardType.METAL]
        self.resistance = []
        self.prize = 2
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.enables_fairy_zone = True

        self.ability = [
            PassiveAbility(
                {
                    "name": "Fairy Zone",
                    "abilityType": AbilityType.PASSIVE_ABILITY,
                    "abilityTrigger": AbilityTrigger.ATTACKED,
                    "onceUsedPerTurn": False,
                    "text": "The Weakness of each of your opponent's Dragon Pokemon in play is now Psychic. (Apply Weakness as x2.)",
                }
            )
        ]
        self.attacks = [
            Attack(
                {
                    "name": "Full Moon Rondo",
                    "damage": 20,
                    "cost": [CardType.PSYCHIC, CardType.COLORLESS],
                    "text": "This attack does 20 more damage for each Benched Pokemon (both yours and your opponent's).",
                }
            )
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
            player = current_player(state)
            opp = opponent_player(state)
            bench_total = len(player.bench) + len(opp.bench)
            dyn = Attack({
                "name": "Full Moon Rondo",
                "damage": 20 + 20 * bench_total,
                "cost": list(action.attack.cost),
                "text": action.attack.text,
            })
            yield from reduce_attack_action(AttackAction(state.turn, self, dyn, action.target), state)


class SSP076LatiasEXFixed(PokemonCard):
    """Fixed Latias ex (SSP 076): clears Eon Blade attack lock properly after next turn or retreat."""

    def __init__(self) -> None:
        super().__init__()
        self.set_name = "SSP"
        self.number = "076"
        self.id = "SSP-076"
        self.name = "Latias ex"
        self.hp = 210
        self.max_hp = 210
        self.pokemonType = PokemonType.EX
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.PSYCHIC
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.DARK]
        self.resistance = [CardType.FIGHTING]
        self.prize = 2
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.grants_free_basic_retreat = True

        self.ability = [
            PassiveAbility(
                {
                    "name": "Skyliner",
                    "abilityType": AbilityType.PASSIVE_ABILITY,
                    "abilityTrigger": AbilityTrigger.RETREAT,
                    "onceUsedPerTurn": False,
                    "text": "Your Basic Pokemon in play have no Retreat Cost.",
                }
            )
        ]
        self.attacks = [
            Attack(
                {
                    "name": "Eon Blade",
                    "damage": 200,
                    "cost": [CardType.PSYCHIC, CardType.PSYCHIC, CardType.COLORLESS],
                    "text": "During your next turn, this Pokemon can't attack.",
                }
            )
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
            player = current_player(state)
            yield from reduce_attack_action(action, state, auto_end_turn=False)
            yield from trigger_powerglass_if_equipped(self, player, state)
            ptcg_utils.next_turn(state)
            if self in player.active:
                _set_all_attacks_lock(self, state)


class TEF145CiphermaniacsCodebreakingFixed(SupporterCard):
    """Fixed Ciphermaniac's Codebreaking (TEF 145): playable when going second on Turn 1."""

    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TEF"
        self.number = "145"
        self.id = "TEF-145"
        self.name = "Ciphermaniac's Codebreaking"
        self.cardType = CardType.NONE
        self.text = "Search your deck for 2 cards, shuffle your deck, then put those cards on top of it in any order."

    def get_actions(self, state):
        player = current_player(state)
        if not player.supporterPlayedTurn and len(player.left) >= 2:
            return [UseSupporterAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseSupporterAction):
            return
        player = current_player(state)
        player.supporterPlayedTurn = True
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        if len(player.left) < 2:
            shuffle_cards(player.left, state)
            return

        pick_spec = choose_card_actions(
            player.id,
            player.id,
            2,
            2,
            list(player.left),
            tips="Ciphermaniac's Codebreaking: Choose 2 cards from your deck to put on top.",
            source=self,
        )
        chosen = yield from reduce_choose_card_actions(pick_spec, state)
        for card in chosen:
            if card in player.left:
                player.left.remove(card)
        shuffle_cards(player.left, state)

        order_spec = choose_card_actions(
            player.id,
            player.id,
            1,
            1,
            list(chosen),
            tips="Choose which card to put on the very top of your deck (drawn first).",
            source=self,
        )
        top_card = (yield from reduce_choose_card_actions(order_spec, state))[0]
        second_card = next((c for c in chosen if c is not top_card), chosen[-1])
        player.left.insert(0, second_card)
        player.left.insert(0, top_card)
        for idx, card in enumerate(player.left, 1):
            card.cardPosition = CardPosition.LEFT
            card.index = idx


# =========================================================================
# BASIC BOX CARDS (8 new cards)
# =========================================================================

class MEG104MegaKangaskhanEX(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "MEG"
        self.number = "104"
        self.id = "MEG-104"
        self.name = "Mega Kangaskhan ex"
        self.hp = 300
        self.max_hp = 300
        self.pokemonType = PokemonType.EX
        self.pokemonRule = PokemonRule.NONE
        self.is_mega_ex = True
        self.stage = Stage.BASIC
        self.cardType = CardType.COLORLESS
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.FIGHTING]
        self.resistance = []
        self.prize = 3
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.abilityUsed = False
        self.ability = [
            ActiveAbility(
                {
                    "name": "Run Errand",
                    "abilityType": AbilityType.ACTIVE_ABILITY,
                    "onceUsedPerTurn": True,
                    "text": "Once during your turn, if this Pokemon is in the Active Spot, you may draw 2 cards. You can't use more than 1 Run Errand Ability each turn.",
                }
            )
        ]
        self.attacks = [
            Attack(
                {
                    "name": "Rapid-Fire Combo",
                    "damage": 200,
                    "cost": [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS],
                    "text": "Flip a coin until you get tails. This attack does 50 more damage for each heads.",
                }
            )
        ]

    def get_actions(self, state):
        actions = []
        player = current_player(state)
        if self.position == PokemonPosition.ACTIVE:
            if not _is_all_attacks_locked(self, state):
                for attack in self.attacks:
                    if check_energy(list(attack.cost), list(self.energy)):
                        for target in opponent_active(state):
                            actions.append(AttackAction(state.turn, self, attack, target))
            if (
                not self.abilityUsed
                and not player.onceUsedTurn.get("Run Errand", False)
                and len(player.left) > 0
            ):
                actions.append(UseAbilityAction(state.turn, self, self.ability[0]))
        return actions

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
        elif isinstance(action, UseAbilityAction):
            player = current_player(state)
            draw_n = min(2, len(player.left))
            if draw_n > 0:
                ptcg_utils.move_cards(
                    player.left[:draw_n],
                    (player.id, CardPosition.LEFT),
                    (player.id, CardPosition.HAND),
                    state,
                )
            self.abilityUsed = True
            player.onceUsedTurn["Run Errand"] = True
        elif isinstance(action, AttackAction):
            heads = 0
            while flip_coin(state) == Coin.HEAD:
                heads += 1
            dyn = Attack({
                "name": "Rapid-Fire Combo",
                "damage": 200 + 50 * heads,
                "cost": list(action.attack.cost),
                "text": action.attack.text,
            })
            yield from reduce_attack_action(AttackAction(state.turn, self, dyn, action.target), state)


class TEF025IronLeavesEX(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TEF"
        self.number = "025"
        self.id = "TEF-025"
        self.name = "Iron Leaves ex"
        self.hp = 220
        self.max_hp = 220
        self.pokemonType = PokemonType.EX
        self.pokemonRule = PokemonRule.FUTURE
        self.stage = Stage.BASIC
        self.cardType = CardType.GRASS
        self.retreat = [CardType.COLORLESS]
        self.weakness = [CardType.FIRE]
        self.resistance = []
        self.prize = 2
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.ability = [
            InstantAbility(
                {
                    "name": "Rapid Vernier",
                    "abilityType": AbilityType.INSTANT_ABILITY,
                    "onceUsedPerTurn": False,
                    "text": "When you play this Pokemon from your hand onto your Bench during your turn, you may switch it with your Active Pokemon. If you do, you may move any amount of Energy from your other Pokemon to this Pokemon.",
                }
            )
        ]
        self.attacks = [
            Attack(
                {
                    "name": "Prism Edge",
                    "damage": 180,
                    "cost": [CardType.GRASS, CardType.GRASS, CardType.COLORLESS],
                    "text": "During your next turn, this Pokemon can't attack.",
                }
            )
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
            player = current_player(state)
            if action.position == PokemonPosition.BENCH and self in player.bench and player.active:
                sw_spec = choose_card_actions(
                    player.id,
                    player.id,
                    0,
                    1,
                    [self],
                    indexed=False,
                    tips="Rapid Vernier: Choose Iron Leaves ex to switch it to Active (or 0 to stay on Bench).",
                    source=self,
                )
                picked = yield from reduce_choose_card_actions(sw_spec, state)
                if picked and self in player.bench and player.active:
                    ptcg_utils.switch_pokemon(self, player.active[0], player)
                    # Optionally move any amount of Energy from other Pokemon to Iron Leaves ex
                    other_energies = []
                    for mon in list(player.bench):
                        for att in list(mon.attachment):
                            if isinstance(att, EnergyCard):
                                other_energies.append(att)
                    if other_energies:
                        e_spec = choose_card_actions(
                            player.id,
                            player.id,
                            0,
                            len(other_energies),
                            other_energies,
                            tips="Rapid Vernier: Choose any Energy from your other Pokemon to move to Iron Leaves ex.",
                            source=self,
                        )
                        chosen_e = yield from reduce_choose_card_actions(e_spec, state)
                        for e_card in chosen_e:
                            src_mon = next((m for m in player.bench if e_card in m.attachment), None)
                            if src_mon is not None:
                                ptcg_utils.move_cards(
                                    e_card,
                                    (player.id, CardPosition.BENCH_ATTACHMENT, src_mon.index),
                                    (player.id, CardPosition.ACTIVE_ATTACHMENT, self.index),
                                    state,
                                )
                                for et in e_card.provides:
                                    if et in src_mon.energy:
                                        src_mon.energy.remove(et)
                                self.energy.extend(e_card.provides)
        elif isinstance(action, AttackAction):
            player = current_player(state)
            yield from reduce_attack_action(action, state, auto_end_turn=False)
            yield from trigger_powerglass_if_equipped(self, player, state)
            ptcg_utils.next_turn(state)
            if self in player.active:
                _set_all_attacks_lock(self, state)


class SSP111Passimian(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "SSP"
        self.number = "111"
        self.id = "SSP-111"
        self.name = "Passimian"
        self.hp = 110
        self.max_hp = 110
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.FIGHTING
        self.retreat = [CardType.COLORLESS]
        self.weakness = [CardType.PSYCHIC]
        self.resistance = []
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.attacks = [
            Attack(
                {
                    "name": "Coordinated Throwing",
                    "damage": 20,
                    "cost": [CardType.FIGHTING, CardType.COLORLESS],
                    "text": "This attack does 20 damage for each of your Basic Pokemon in play.",
                }
            )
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
            basics = sum(1 for m in current_all_pokemon(state) if m.stage == Stage.BASIC)
            dyn = Attack({
                "name": "Coordinated Throwing",
                "damage": 20 * basics,
                "cost": list(action.attack.cost),
                "text": action.attack.text,
            })
            yield from reduce_attack_action(AttackAction(state.turn, self, dyn, action.target), state)


class SSP056ChienPao(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "SSP"
        self.number = "056"
        self.id = "SSP-056"
        self.name = "Chien-Pao"
        self.hp = 120
        self.max_hp = 120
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
        self.ability = [
            InstantAbility(
                {
                    "name": "Snow Sink",
                    "abilityType": AbilityType.INSTANT_ABILITY,
                    "onceUsedPerTurn": False,
                    "text": "When you play this Pokemon from your hand onto your Bench during your turn, you may discard a Stadium in play.",
                }
            )
        ]
        self.attacks = [
            Attack(
                {
                    "name": "Icicle Loop",
                    "damage": 120,
                    "cost": [CardType.WATER, CardType.WATER, CardType.COLORLESS],
                    "text": "Put an Energy attached to this Pokemon into your hand.",
                }
            )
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
            player = current_player(state)
            if action.position == PokemonPosition.BENCH and state.stadium:
                pick_spec = choose_card_actions(
                    player.id,
                    player.id,
                    0,
                    1,
                    list(state.stadium),
                    indexed=False,
                    tips="Snow Sink: You may discard the Stadium in play.",
                    source=self,
                )
                picked = yield from reduce_choose_card_actions(pick_spec, state)
                if picked and picked[0] in state.stadium:
                    st_card = picked[0]
                    res = st_card.reduce_action(DiscardStadiumAction(st_card.playedFrom, st_card), state)
                    if inspect.isgenerator(res):
                        yield from res
        elif isinstance(action, AttackAction):
            player = current_player(state)
            yield from reduce_attack_action(action, state, auto_end_turn=False)
            attached_e = [c for c in list(self.attachment) if isinstance(c, EnergyCard)]
            if attached_e and self in player.active:
                e_spec = choose_card_actions(
                    player.id,
                    player.id,
                    1,
                    1,
                    attached_e,
                    indexed=True,
                    tips="Icicle Loop: Choose 1 Energy attached to Chien-Pao to put into your hand.",
                    source=self,
                )
                e_card = (yield from reduce_choose_card_actions(e_spec, state))[0]
                ptcg_utils.move_cards(
                    e_card,
                    (player.id, CardPosition.ACTIVE_ATTACHMENT, self.index),
                    (player.id, CardPosition.HAND),
                    state,
                )
                for et in e_card.provides:
                    if et in self.energy:
                        self.energy.remove(et)
            yield from trigger_powerglass_if_equipped(self, player, state)
            ptcg_utils.next_turn(state)


class TWM064WellspringMaskOgerponEX(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TWM"
        self.number = "064"
        self.id = "TWM-064"
        self.name = "Wellspring Mask Ogerpon ex"
        self.hp = 210
        self.max_hp = 210
        self.pokemonType = PokemonType.EX
        self.pokemonRule = PokemonRule.TERA
        self.stage = Stage.BASIC
        self.cardType = CardType.WATER
        self.retreat = [CardType.COLORLESS]
        self.weakness = [CardType.LIGHTNING]
        self.resistance = []
        self.prize = 2
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.attacks = [
            Attack(
                {
                    "name": "Sob",
                    "damage": 20,
                    "cost": [CardType.COLORLESS],
                    "text": "During your opponent's next turn, the Defending Pokemon can't retreat.",
                }
            ),
            Attack(
                {
                    "name": "Torrential Pump",
                    "damage": 100,
                    "cost": [CardType.WATER, CardType.COLORLESS, CardType.COLORLESS],
                    "text": "You may shuffle 3 Energy attached to this Pokemon into your deck. If you do, this attack also does 120 damage to 1 of your opponent's Benched Pokemon.",
                }
            ),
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
            player = current_player(state)
            opponent = opponent_player(state)
            if action.attack.name == "Torrential Pump":
                yield from reduce_attack_action(action, state, auto_end_turn=False)
                attached_e = [c for c in list(self.attachment) if isinstance(c, EnergyCard)]
                if len(attached_e) >= 3 and opponent.bench and self in player.active:
                    pick_spec = choose_card_actions(
                        player.id,
                        opponent.id,
                        0,
                        1,
                        opponent.bench,
                        indexed=True,
                        tips="Torrential Pump: Choose 1 opponent Benched Pokemon for 120 dmg (shuffles 3 Energy back into deck), or 0 to decline.",
                        source=self,
                    )
                    chosen = yield from reduce_choose_card_actions(pick_spec, state)
                    if chosen and chosen[0] in opponent.bench:
                        for e_card in attached_e[:3]:
                            ptcg_utils.move_cards(
                                e_card,
                                (player.id, CardPosition.ACTIVE_ATTACHMENT, self.index),
                                (player.id, CardPosition.LEFT),
                                state,
                            )
                            for et in e_card.provides:
                                if et in self.energy:
                                    self.energy.remove(et)
                        shuffle_cards(player.left, state)
                        b_tgt = chosen[0]
                        if not _is_bench_protected_from_attack_damage(b_tgt, opponent):
                            b_tgt.hp -= 120
                            if b_tgt.hp <= 0:
                                yield from _handle_knockout(b_tgt, player, opponent, state)
                yield from trigger_powerglass_if_equipped(self, player, state)
                ptcg_utils.next_turn(state)
            else:
                yield from reduce_attack_action(action, state)


class DLR088TalonflameEX(PokemonCard):
    """Talonflame ex (DLR 088): Stage 2, 280 HP, Excited Dive (from hand onto Bench), Talon Hunt."""

    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DLR"
        self.number = "088"
        self.id = "DLR-088"
        self.name = "Talonflame ex"
        self.hp = 280
        self.max_hp = 280
        self.pokemonType = PokemonType.EX
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.STAGE_2
        self.cardType = CardType.COLORLESS
        self.retreat = []
        self.weakness = [CardType.LIGHTNING]
        self.resistance = [CardType.FIGHTING]
        self.prize = 2
        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Fletchinder"]
        self.evolved = []
        self.ability = [
            ActiveAbility(
                {
                    "name": "Excited Dive",
                    "abilityType": AbilityType.ACTIVE_ABILITY,
                    "onceUsedPerTurn": False,
                    "text": "Once during your turn, if this Pokemon is in your hand, and if you have any Colorless Mega Evolution Pokemon ex in play, you may put this Pokemon onto your Bench.",
                }
            )
        ]
        self.attacks = [
            Attack(
                {
                    "name": "Talon Hunt",
                    "damage": 150,
                    "cost": [CardType.COLORLESS, CardType.COLORLESS],
                    "text": "You may search your deck for up to 2 cards and put them into your hand. Then, shuffle your deck.",
                }
            )
        ]

    def get_hand_ability_actions(self, state):
        player = current_player(state)
        if self not in player.hand:
            return []
        if len(player.bench) >= int(getattr(player, "benchSize", 5)):
            return []
        has_colorless_mega = any(
            getattr(m, "is_mega_ex", False) and getattr(m, "cardType", None) == CardType.COLORLESS
            for m in current_all_pokemon(state)
        )
        if has_colorless_mega:
            return [UseAbilityAction(state.turn, self, self.ability[0])]
        return []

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
        elif isinstance(action, UseAbilityAction):
            player = current_player(state)
            if self in player.hand and len(player.bench) < int(getattr(player, "benchSize", 5)):
                self.position = PokemonPosition.BENCH
                ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.BENCH), state)
        elif isinstance(action, AttackAction):
            player = current_player(state)
            yield from reduce_attack_action(action, state, auto_end_turn=False)
            if player.left:
                pick_spec = choose_card_actions(
                    player.id,
                    player.id,
                    0,
                    min(2, len(player.left)),
                    list(player.left),
                    tips="Talon Hunt: Search your deck for up to 2 cards to put into your hand.",
                    source=self,
                )
                chosen = yield from reduce_choose_card_actions(pick_spec, state)
                for card in chosen:
                    if card in player.left:
                        ptcg_utils.move_cards(card, (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
                shuffle_cards(player.left, state)
            yield from trigger_powerglass_if_equipped(self, player, state)
            ptcg_utils.next_turn(state)


class SCR135GlassTrumpet(ItemCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "SCR"
        self.number = "135"
        self.id = "SCR-135"
        self.name = "Glass Trumpet"
        self.cardType = CardType.NONE
        self.text = "You can use this card only if you have any Tera Pokemon in play. Choose up to 2 of your Benched Colorless Pokemon and attach a Basic Energy card from your discard pile to each of them."

    def get_actions(self, state):
        player = current_player(state)
        if not has_tera_in_play(player):
            return []
        has_e = any(c.superType == SuperType.ENERGY and c.energyType == EnergyType.BASIC for c in player.discard)
        has_c_bench = any(m.cardType == CardType.COLORLESS for m in player.bench)
        if has_e and has_c_bench:
            return [UseItemAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseItemAction):
            return
        player = current_player(state)
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        c_bench = [m for m in player.bench if m.cardType == CardType.COLORLESS]
        basic_e = [c for c in player.discard if c.superType == SuperType.ENERGY and c.energyType == EnergyType.BASIC]
        if not c_bench or not basic_e:
            return
        max_targets = min(2, len(c_bench), len(basic_e))
        t_spec = choose_card_actions(
            player.id,
            player.id,
            1,
            max_targets,
            c_bench,
            indexed=True,
            tips=f"Glass Trumpet: Choose up to {max_targets} Benched Colorless Pokemon.",
            source=self,
        )
        targets = yield from reduce_choose_card_actions(t_spec, state)
        for tgt in targets:
            rem_e = [c for c in player.discard if c.superType == SuperType.ENERGY and c.energyType == EnergyType.BASIC]
            if not rem_e or tgt not in player.bench:
                break
            e_spec = choose_card_actions(
                player.id,
                player.id,
                1,
                1,
                rem_e,
                indexed=True,
                tips=f"Glass Trumpet: Choose 1 Basic Energy from discard to attach to {tgt.name}.",
                source=self,
            )
            e_card = (yield from reduce_choose_card_actions(e_spec, state))[0]
            tgt.energy.extend(e_card.provides)
            ptcg_utils.move_cards(
                e_card,
                (player.id, CardPosition.DISCARD),
                (player.id, CardPosition.BENCH_ATTACHMENT, tgt.index),
                state,
            )


class JTG151LilliesPearl(ToolCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "JTG"
        self.number = "151"
        self.id = "JTG-151"
        self.name = "Lillie's Pearl"
        self.cardType = CardType.NONE
        self.reduces_lillies_prizes = 1
        self.hasAttached = False
        self.attachedTo = None
        self.text = "If the Lillie's Pokemon this card is attached to is Knocked Out by damage from an attack from your opponent's Pokemon, that player takes 1 fewer Prize card."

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


class SCR131AreaZeroUnderdepths(StadiumCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "SCR"
        self.number = "131"
        self.id = "SCR-131"
        self.name = "Area Zero Underdepths"
        self.cardType = CardType.NONE
        self.expands_tera_bench = True
        self.playedFrom = None
        self.text = "Each player who has any Tera Pokemon in play can have up to 8 Pokemon on their Bench."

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
            sync_area_zero_bench_sizes(state)
        elif isinstance(action, DiscardStadiumAction):
            if self in state.stadium:
                state.stadium.remove(self)
            sync_area_zero_bench_sizes(state)
            owner = (
                state.player1
                if self.playedFrom == PlayerId.PLAYER1
                else state.player2
                if self.playedFrom == PlayerId.PLAYER2
                else player
            )
            other = state.player2 if owner is state.player1 else state.player1
            discard_card(owner, self)
            yield from enforce_bench_limit_for_player(owner, state)
            yield from enforce_bench_limit_for_player(other, state)


# =========================================================================
# SLOWKING CARDS (12 new cards)
# =========================================================================

class SCR057Slowpoke(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "SCR"
        self.number = "057"
        self.id = "SCR-057"
        self.name = "Slowpoke"
        self.hp = 80
        self.max_hp = 80
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.PSYCHIC
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.DARK]
        self.resistance = [CardType.FIGHTING]
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.attacks = [
            Attack({"name": "Dangle Tail", "damage": 0, "cost": [CardType.COLORLESS], "text": "Put a Pokemon from your discard pile into your hand."}),
            Attack({"name": "Tackle", "damage": 30, "cost": [CardType.PSYCHIC, CardType.COLORLESS], "text": ""}),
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
            yield from _execute_copied_attack(self, self, action.attack, action.target, state)


class SCR058Slowking(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "SCR"
        self.number = "058"
        self.id = "SCR-058"
        self.name = "Slowking"
        self.hp = 120
        self.max_hp = 120
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.STAGE_1
        self.cardType = CardType.PSYCHIC
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.DARK]
        self.resistance = [CardType.FIGHTING]
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Slowpoke"]
        self.evolved = []
        self.attacks = [
            Attack(
                {
                    "name": "Seek Inspiration",
                    "damage": 0,
                    "cost": [CardType.PSYCHIC, CardType.COLORLESS],
                    "text": "Discard the top card of your deck, and if that card is a Pokemon that doesn't have a Rule Box, choose 1 of its attacks and use it as this attack.",
                }
            ),
            Attack({"name": "Super Psy Bolt", "damage": 120, "cost": [CardType.PSYCHIC, CardType.PSYCHIC, CardType.COLORLESS], "text": ""}),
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
            if action.attack.name == "Seek Inspiration":
                yield from _resolve_seek_inspiration(self, action.target, state)
            else:
                yield from reduce_attack_action(action, state)


class SFA047Kyurem(PokemonCard):
    """Shrouded Fable #47 Kyurem: Plasma Bane + Trifrost (110 to 3 Pokemon)."""

    def __init__(self) -> None:
        super().__init__()
        self.set_name = "SFA"
        self.number = "047"
        self.id = "SFA-047"
        self.name = "Kyurem"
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
        self.ability = [
            PassiveAbility(
                {
                    "name": "Plasma Bane",
                    "abilityType": AbilityType.PASSIVE_ABILITY,
                    "abilityTrigger": AbilityTrigger.ATTACKED,
                    "onceUsedPerTurn": False,
                    "text": "If your opponent has any cards in their discard pile that have 'Colress' in the name, this Pokemon can use the Trifrost attack for {C}.",
                }
            )
        ]
        self.attacks = [
            Attack(
                {
                    "name": "Trifrost",
                    "damage": 110,
                    "cost": [CardType.WATER, CardType.WATER, CardType.METAL, CardType.METAL, CardType.COLORLESS],
                    "text": "Discard all Energy from this Pokemon. This attack does 110 damage to 3 of your opponent's Pokemon.",
                }
            )
        ]

    def get_actions(self, state):
        if self.position != PokemonPosition.ACTIVE or _is_all_attacks_locked(self, state):
            return []
        opp = opponent_player(state)
        has_colress = any("colress" in str(getattr(c, "name", "")).lower() for c in opp.discard)
        actions = []
        for attack in self.attacks:
            req_cost = [CardType.COLORLESS] if has_colress else list(attack.cost)
            if check_energy(req_cost, list(self.energy)):
                for target in opponent_active(state):
                    actions.append(AttackAction(state.turn, self, attack, target))
        return actions

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            yield from _execute_copied_attack(self, self, action.attack, action.target, state)


class CRI061Metagross(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "CRI"
        self.number = "061"
        self.id = "CRI-061"
        self.name = "Metagross"
        self.hp = 180
        self.max_hp = 180
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.STAGE_2
        self.cardType = CardType.METAL
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.FIRE]
        self.resistance = [CardType.GRASS]
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Metang"]
        self.evolved = []
        self.attacks = [
            Attack({"name": "Bounce Back", "damage": 60, "cost": [CardType.METAL], "text": "Switch out your opponent's Active Pokemon to the Bench."}),
            Attack({"name": "Metallic Hammer", "damage": 150, "cost": [CardType.METAL, CardType.METAL, CardType.METAL, CardType.COLORLESS], "text": "You may discard 3 Metal Energy from this Pokemon and have this attack do 150 more damage."}),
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
            yield from _execute_copied_attack(self, self, action.attack, action.target, state)


class PBL041Annihilape(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "PBL"
        self.number = "041"
        self.id = "PBL-041"
        self.name = "Annihilape"
        self.hp = 150
        self.max_hp = 150
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.STAGE_2
        self.cardType = CardType.PSYCHIC
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.DARK]
        self.resistance = [CardType.FIGHTING]
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Primeape"]
        self.evolved = []
        self.has_durable_body = True
        self.ability = [
            PassiveAbility(
                {
                    "name": "Durable Body",
                    "abilityType": AbilityType.PASSIVE_ABILITY,
                    "abilityTrigger": AbilityTrigger.ATTACKED,
                    "onceUsedPerTurn": False,
                    "text": "If this Pokemon would be Knocked Out by damage from an attack, flip a coin. If heads, this Pokemon is not Knocked Out, and its remaining HP becomes 10.",
                }
            )
        ]
        self.attacks = [
            Attack({"name": "Ghostly Blow", "damage": 100, "cost": [CardType.PSYCHIC, CardType.PSYCHIC], "text": "Place 5 damage counters on 1 of your opponent's Benched Pokemon."})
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
            yield from _execute_copied_attack(self, self, action.attack, action.target, state)


class POR052Drapion(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "POR"
        self.number = "052"
        self.id = "POR-052"
        self.name = "Drapion"
        self.hp = 140
        self.max_hp = 140
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.STAGE_1
        self.cardType = CardType.DARK
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.FIGHTING]
        self.resistance = []
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Skorupi"]
        self.evolved = []
        self.attacks = [
            Attack({"name": "Wrack Down", "damage": 60, "cost": [CardType.DARK, CardType.DARK], "text": ""}),
            Attack({"name": "Hazardous Tail", "damage": 100, "cost": [CardType.DARK, CardType.DARK, CardType.DARK], "text": "This Pokemon also does 70 damage to itself. Your opponent's Active Pokemon is now Paralyzed and Poisoned."}),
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
            yield from _execute_copied_attack(self, self, action.attack, action.target, state)


class DRI078Zeraora(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "078"
        self.id = "DRI-078"
        self.name = "Zeraora"
        self.hp = 100
        self.max_hp = 100
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.LIGHTNING
        self.retreat = [CardType.COLORLESS]
        self.weakness = [CardType.FIGHTING]
        self.resistance = []
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.attacks = [
            Attack({"name": "Scratch", "damage": 20, "cost": [CardType.COLORLESS], "text": ""}),
            Attack({"name": "Thunder Raid", "damage": 0, "cost": [CardType.LIGHTNING, CardType.LIGHTNING, CardType.LIGHTNING], "text": "Discard all Energy from this Pokemon, and this attack does 210 damage to 1 of your opponent's Benched Pokemon ex."}),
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
            yield from _execute_copied_attack(self, self, action.attack, action.target, state)


class C30066MewEX(PokemonCard):
    """30th Celebration #66 Mew ex: Memory Helix + Teleportation Burst."""

    def __init__(self) -> None:
        super().__init__()
        self.set_name = "30C"
        self.number = "066"
        self.id = "30C-066"
        self.name = "Mew ex"
        self.hp = 160
        self.max_hp = 160
        self.pokemonType = PokemonType.EX
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.PSYCHIC
        self.retreat = []
        self.weakness = [CardType.DARK]
        self.resistance = [CardType.FIGHTING]
        self.prize = 2
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.ability = [
            PassiveAbility(
                {
                    "name": "Memory Helix",
                    "abilityType": AbilityType.PASSIVE_ABILITY,
                    "abilityTrigger": AbilityTrigger.ATTACKED,
                    "onceUsedPerTurn": False,
                    "text": "This Pokemon can use the attacks of any of your Benched Pokemon. (You still need the necessary Energy to use each attack.)",
                }
            )
        ]
        self.attacks = [
            Attack(
                {
                    "name": "Teleportation Burst",
                    "damage": 30,
                    "cost": [CardType.PSYCHIC],
                    "text": "You may switch this Pokemon with 1 of your Benched Pokemon.",
                }
            )
        ]

    def get_actions(self, state):
        if self.position != PokemonPosition.ACTIVE or _is_all_attacks_locked(self, state):
            return []
        player = current_player(state)
        targets = opponent_active(state)
        actions = []
        seen_names: set[str] = set()

        for attack in self.attacks:
            if check_energy(list(attack.cost), list(self.energy)):
                seen_names.add(attack.name)
                for target in targets:
                    actions.append(AttackAction(state.turn, self, attack, target))

        for bench_mon in player.bench:
            for b_atk in getattr(bench_mon, "attacks", []):
                if b_atk.name in seen_names:
                    continue
                if check_energy(list(b_atk.cost), list(self.energy)):
                    seen_names.add(b_atk.name)
                    for target in targets:
                        actions.append(AttackAction(state.turn, self, b_atk, target))
        return actions

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            player = current_player(state)
            if action.attack.name == "Teleportation Burst":
                yield from reduce_attack_action(action, state, auto_end_turn=False)
                if player.bench and self in player.active:
                    sw_spec = choose_card_actions(
                        player.id,
                        player.id,
                        0,
                        1,
                        list(player.bench),
                        indexed=True,
                        tips="Teleportation Burst: You may switch Mew ex with 1 of your Benched Pokemon.",
                        source=self,
                    )
                    picked = yield from reduce_choose_card_actions(sw_spec, state)
                    if picked and picked[0] in player.bench and self in player.active:
                        ptcg_utils.switch_pokemon(picked[0], self, player)
                yield from trigger_powerglass_if_equipped(self, player, state)
                ptcg_utils.next_turn(state)
            else:
                yield from _execute_copied_attack(self, self, action.attack, action.target, state)


class PFL094WondrousPatch(ItemCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "PFL"
        self.number = "094"
        self.id = "PFL-094"
        self.name = "Wondrous Patch"
        self.cardType = CardType.NONE
        self.text = "Attach a Basic Psychic Energy card from your discard pile to 1 of your Benched Psychic Pokemon."

    def get_actions(self, state):
        player = current_player(state)
        has_p_e = any(
            c.superType == SuperType.ENERGY
            and c.energyType == EnergyType.BASIC
            and c.cardType == CardType.PSYCHIC
            for c in player.discard
        )
        has_p_bench = any(m.cardType == CardType.PSYCHIC for m in player.bench)
        if has_p_e and has_p_bench:
            return [UseItemAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseItemAction):
            return
        player = current_player(state)
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        energies = [
            c
            for c in player.discard
            if c.superType == SuperType.ENERGY
            and c.energyType == EnergyType.BASIC
            and c.cardType == CardType.PSYCHIC
        ]
        targets = [m for m in player.bench if m.cardType == CardType.PSYCHIC]
        if not energies or not targets:
            return
        e_spec = choose_card_actions(
            player.id,
            player.id,
            1,
            1,
            energies,
            indexed=True,
            tips="Wondrous Patch: Choose 1 Basic Psychic Energy from your discard pile.",
            source=self,
        )
        e_card = (yield from reduce_choose_card_actions(e_spec, state))[0]
        t_spec = choose_card_actions(
            player.id,
            player.id,
            1,
            1,
            targets,
            indexed=True,
            tips=f"Wondrous Patch: Choose 1 Benched Psychic Pokemon to attach {e_card.name} to.",
            source=self,
        )
        tgt = (yield from reduce_choose_card_actions(t_spec, state))[0]
        tgt.energy.extend(e_card.provides)
        ptcg_utils.move_cards(
            e_card,
            (player.id, CardPosition.DISCARD),
            (player.id, CardPosition.BENCH_ATTACHMENT, tgt.index),
            state,
        )


class SFA063Powerglass(ToolCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "SFA"
        self.number = "063"
        self.id = "SFA-063"
        self.name = "Powerglass"
        self.cardType = CardType.NONE
        self.recharges_basic_energy = True
        self.hasAttached = False
        self.attachedTo = None
        self.text = "At the end of your turn (after your attack), if the Pokemon this card is attached to is in the Active Spot, you may attach a Basic Energy card from your discard pile to it."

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


class SFA054AcademyAtNight(StadiumCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "SFA"
        self.number = "054"
        self.id = "SFA-054"
        self.name = "Academy at Night"
        self.cardType = CardType.NONE
        self.playedFrom = None
        self.ability = [
            ActiveAbility(
                {
                    "name": "Academy at Night",
                    "abilityType": AbilityType.ACTIVE_ABILITY,
                    "onceUsedPerTurn": True,
                    "text": "Once during each player's turn, that player may put a card from their hand on top of their deck.",
                }
            )
        ]
        self.text = "Once during each player's turn, that player may put a card from their hand on top of their deck."

    def get_actions(self, state):
        player = current_player(state)
        if (
            not player.stadiumPlayedTurn
            and self in player.hand
            and not any(s.name == self.name for s in state.stadium)
        ):
            return [PutStadiumAction(player.id, self)]
        return []

    def get_in_play_actions(self, state):
        player = current_player(state)
        if self in state.stadium and len(player.hand) > 0 and not player.onceUsedTurn.get("Academy at Night", False):
            return [UseAbilityAction(state.turn, self, self.ability[0])]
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
        elif isinstance(action, UseAbilityAction):
            if not player.hand:
                return
            pick_spec = choose_card_actions(
                player.id,
                player.id,
                1,
                1,
                list(player.hand),
                indexed=True,
                tips="Academy at Night: Choose 1 card from your hand to put on top of your deck.",
                source=self,
            )
            chosen = (yield from reduce_choose_card_actions(pick_spec, state))[0]
            if chosen in player.hand:
                player.hand.remove(chosen)
                for idx, c in enumerate(player.hand, 1):
                    c.index = idx
                player.left.insert(0, chosen)
                for idx, c in enumerate(player.left, 1):
                    c.cardPosition = CardPosition.LEFT
                    c.index = idx
            player.onceUsedTurn["Academy at Night"] = True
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


class POR088TelepathicPsychicEnergy(EnergyCard):
    """Special Psychic Energy (POR 088): on attach from hand to a Psychic Pokemon, search up to 2 Basic Psychic Pokemon to Bench."""

    def __init__(self) -> None:
        super().__init__()
        self.set_name = "POR"
        self.number = "088"
        self.id = "POR-088"
        self.name = "Telepathic Psychic Energy"
        self.cardType = CardType.PSYCHIC
        self.energyType = EnergyType.SPECIAL
        self.provides = [CardType.PSYCHIC]
        self.text = "As long as this card is attached to a Pokemon, it provides {P} Energy. When you attach this card from your hand to a {P} Pokemon, search your deck for up to 2 Basic {P} Pokemon and put them onto your Bench. Then, shuffle your deck."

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
        target_pos = (
            CardPosition.ACTIVE_ATTACHMENT
            if target.cardPosition == CardPosition.ACTIVE
            else CardPosition.BENCH_ATTACHMENT
        )
        target.energy.extend(self.provides)
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, target_pos, target.index), state)
        player.energyPlayedTurn = True

        if getattr(target, "cardType", None) == CardType.PSYCHIC and player.left:
            free_slots = max(0, int(getattr(player, "benchSize", 5)) - len(player.bench))
            candidates = [
                c
                for c in player.left
                if isinstance(c, PokemonCard)
                and c.stage == Stage.BASIC
                and c.cardType == CardType.PSYCHIC
            ]
            if free_slots > 0 and candidates:
                max_pick = min(2, free_slots, len(candidates))
                p_spec = choose_card_actions(
                    player.id,
                    player.id,
                    0,
                    max_pick,
                    candidates,
                    tips=f"Telepathic Psychic Energy: Search your deck for up to {max_pick} Basic Psychic Pokemon to Bench.",
                    source=self,
                )
                chosen = yield from reduce_choose_card_actions(p_spec, state)
                for mon in chosen:
                    if mon in player.left and len(player.bench) < int(getattr(player, "benchSize", 5)):
                        mon.position = PokemonPosition.BENCH
                        ptcg_utils.move_cards(mon, (player.id, CardPosition.LEFT), (player.id, CardPosition.BENCH), state)
            shuffle_cards(player.left, state)


class TWM166BoomerangEnergy(EnergyCard):
    """Special Energy (TWM 166): provides {C}, re-attaches when discarded by an attack effect."""

    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TWM"
        self.number = "166"
        self.id = "TWM-166"
        self.name = "Boomerang Energy"
        self.cardType = CardType.COLORLESS
        self.energyType = EnergyType.SPECIAL
        self.provides = [CardType.COLORLESS]
        self.returns_on_attack_discard = True
        self.text = "As long as this card is attached to a Pokemon, it provides {C} Energy. If this card is discarded by an effect of an attack used by the Pokemon this card is attached to, attach this card from your discard pile to that Pokemon after attacking."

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
        target_pos = (
            CardPosition.ACTIVE_ATTACHMENT
            if target.cardPosition == CardPosition.ACTIVE
            else CardPosition.BENCH_ATTACHMENT
        )
        target.energy.extend(self.provides)
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, target_pos, target.index), state)
        player.energyPlayedTurn = True
