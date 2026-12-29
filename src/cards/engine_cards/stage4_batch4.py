from __future__ import annotations

import inspect

import ptcg.core.reducer as ptcg_reducer
import ptcg.utils.utils as ptcg_utils
from ptcg.core.ability import ActiveAbility, InstantAbility, PassiveAbility
from ptcg.core.action import (
    AttackAction,
    DiscardStadiumAction,
    EvolvePokemonAction,
    PlayPokemonAction,
    PutStadiumAction,
    UseAbilityAction,
    UseItemAction,
    choose_card_actions,
)
from ptcg.core.attack import Attack
from ptcg.core.card import (
    Card,
    EnergyCard,
    ItemCard,
    PokemonCard,
    StadiumCard,
    ToolCard,
)
from ptcg.core.card_registry import registry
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
)
from ptcg.core.reducer import (
    _handle_knockout,
    reduce_attack_action,
    reduce_choose_card_actions,
)
from ptcg.utils.utils import (
    check_energy,
    current_all_pokemon,
    current_player,
    discard_card,
    flip_coin,
    opponent_active,
    opponent_player,
    shuffle_cards,
)
from src.cards.engine_cards.stage2_batch3 import pokemon_max_hp
from src.cards.engine_cards.stage4_batch2 import trigger_powerglass_if_equipped
from src.cards.engine_cards.stage4_batch3 import (
    has_watchtower_in_play,
    sync_meganium_wild_growth,
)
from src.cards.engine_cards.stage4_nzoroark import (
    _is_all_attacks_locked,
    _set_all_attacks_lock,
)

_BASIC_TO_STAGE2_CACHE: dict[str, set[str]] | None = None


def _build_stage2_basic_map() -> dict[str, set[str]]:
    global _BASIC_TO_STAGE2_CACHE
    if _BASIC_TO_STAGE2_CACHE is not None:
        return _BASIC_TO_STAGE2_CACHE

    stage1_to_basics: dict[str, set[str]] = {}
    stage2_to_stage1s: dict[str, set[str]] = {}

    for cls in list(getattr(registry, "_cards", {}).values()):
        try:
            inst = cls()
        except Exception:
            continue
        if not isinstance(inst, PokemonCard):
            continue
        if inst.stage == Stage.STAGE_1:
            stage1_to_basics.setdefault(inst.name, set()).update(getattr(inst, "evolveFrom", []))
        elif inst.stage == Stage.STAGE_2:
            stage2_to_stage1s.setdefault(inst.name, set()).update(getattr(inst, "evolveFrom", []))

    mapping: dict[str, set[str]] = {}
    for s2_name, s1_names in stage2_to_stage1s.items():
        basics: set[str] = set()
        for s1 in s1_names:
            if s1 in stage1_to_basics:
                basics.update(stage1_to_basics[s1])
            else:
                basics.add(s1)
        mapping[s2_name] = basics

    _BASIC_TO_STAGE2_CACHE = mapping
    return mapping


def invalidate_stage2_cache() -> None:
    global _BASIC_TO_STAGE2_CACHE
    _BASIC_TO_STAGE2_CACHE = None


def has_legendary_pyroduct_in_play(state) -> bool:
    return any(getattr(s, "suppresses_evolution_abilities", False) for s in getattr(state, "stadium", []))


def has_iron_thorns_active(state) -> bool:
    for pl in (state.player1, state.player2):
        for mon in getattr(pl, "active", []):
            if getattr(mon, "suppresses_rulebox_abilities", False):
                return True
    return False


def is_future_pokemon(mon: PokemonCard) -> bool:
    if getattr(mon, "is_future", False):
        return True
    if hasattr(PokemonRule, "FUTURE") and getattr(mon, "pokemonRule", None) == PokemonRule.FUTURE:
        return True
    return str(getattr(mon, "name", "")).startswith("Iron ")


def has_rule_box(mon: PokemonCard) -> bool:
    if getattr(mon, "pokemonType", None) == PokemonType.EX:
        return True
    rule = getattr(mon, "pokemonRule", PokemonRule.NONE)
    if rule not in (PokemonRule.NONE, None):
        # Ancient/Future alone are not Rule Boxes unless the Pokemon is ex/V/Radiant/etc.
        non_rb = {PokemonRule.NONE}
        for attr in ("ANCIENT", "FUTURE"):
            if hasattr(PokemonRule, attr):
                non_rb.add(getattr(PokemonRule, attr))
        if rule not in non_rb:
            return True
    return False


def is_pokemon_ability_suppressed(mon: PokemonCard, state) -> bool:
    """Unified check for Watchtower (Colorless), Legendary Pyroduct (Evolution), and Iron Thorns ex (Rule Box)."""
    if has_watchtower_in_play(state) and getattr(mon, "cardType", None) == CardType.COLORLESS:
        return True
    if has_legendary_pyroduct_in_play(state) and getattr(mon, "stage", Stage.BASIC) != Stage.BASIC:
        return True
    if has_iron_thorns_active(state) and has_rule_box(mon) and not is_future_pokemon(mon):
        return True
    return False


def is_patrat_watchful_eye_active(state) -> bool:
    for pl in (state.player1, state.player2):
        for mon in list(pl.active) + list(pl.bench):
            if getattr(mon, "blocks_damage_counter_moves", False) and not is_pokemon_ability_suppressed(mon, state):
                return True
    return False


# =========================================================================
# DRAGAPULT DUSKNOIR CARDS
# =========================================================================

class CRI070Patrat(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "CRI"
        self.number = "070"
        self.id = "CRI-070"
        self.name = "Patrat"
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
        self.blocks_damage_counter_moves = True
        self.ability = [
            PassiveAbility(
                {
                    "name": "Watchful Eye",
                    "abilityType": AbilityType.PASSIVE_ABILITY,
                    "abilityTrigger": AbilityTrigger.ATTACKED,
                    "onceUsedPerTurn": False,
                    "text": "Damage counters on each Pokemon (both yours and your opponent's) can't be moved to other Pokemon.",
                }
            )
        ]
        self.attacks = [Attack({"name": "Bite", "damage": 10, "cost": [CardType.COLORLESS], "text": ""})]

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


class PFL014Moltres(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "PFL"
        self.number = "014"
        self.id = "PFL-014"
        self.name = "Moltres"
        self.hp = 120
        self.max_hp = 120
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
        self.attacks = [
            Attack(
                {
                    "name": "Fighting Wings",
                    "damage": 20,
                    "cost": [CardType.FIRE],
                    "text": "If your opponent's Active Pokemon is a Pokemon ex, this attack does 90 more damage.",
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
            dmg = 110 if getattr(action.target, "pokemonType", None) == PokemonType.EX else 20
            dyn = Attack({"name": "Fighting Wings", "damage": dmg, "cost": list(action.attack.cost), "text": action.attack.text})
            yield from reduce_attack_action(AttackAction(state.turn, self, dyn, action.target), state)


# =========================================================================
# DRAGAPULT BLAZIKEN CARDS
# =========================================================================

class DRI040Torchic(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "040"
        self.id = "DRI-040"
        self.name = "Torchic"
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
        self.attacks = [
            Attack({"name": "Collect", "damage": 0, "cost": [CardType.COLORLESS], "text": "Draw a card."}),
            Attack({"name": "Combustion", "damage": 10, "cost": [CardType.FIRE], "text": ""}),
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
            if action.attack.name == "Collect":
                player = current_player(state)
                if player.left:
                    ptcg_utils.move_cards(player.left[0], (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
                yield from trigger_powerglass_if_equipped(self, player, state)
                ptcg_utils.next_turn(state)
            else:
                yield from reduce_attack_action(action, state)


class DRI041Combusken(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "041"
        self.id = "DRI-041"
        self.name = "Combusken"
        self.hp = 100
        self.max_hp = 100
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.STAGE_1
        self.cardType = CardType.FIRE
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.WATER]
        self.resistance = []
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Torchic"]
        self.evolved = []
        self.attacks = [
            Attack({"name": "Combustion", "damage": 20, "cost": [CardType.COLORLESS], "text": ""}),
            Attack({"name": "Double Kick", "damage": 40, "cost": [CardType.FIRE, CardType.COLORLESS], "text": "Flip 2 coins. This attack does 40 damage for each heads."}),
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
            if action.attack.name == "Double Kick":
                heads = sum(1 for _ in range(2) if flip_coin(state) == Coin.HEAD)
                dyn = Attack({"name": "Double Kick", "damage": 40 * heads, "cost": list(action.attack.cost), "text": action.attack.text})
                yield from reduce_attack_action(AttackAction(state.turn, self, dyn, action.target), state)
            else:
                yield from reduce_attack_action(action, state)


class JTG024BlazikenEX(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "JTG"
        self.number = "024"
        self.id = "JTG-024"
        self.name = "Blaziken ex"
        self.hp = 320
        self.max_hp = 320
        self.pokemonType = PokemonType.EX
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.STAGE_2
        self.cardType = CardType.FIRE
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.WATER]
        self.resistance = []
        self.prize = 2
        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Combusken"]
        self.evolved = []
        self.abilityUsed = False
        self.ability = [
            ActiveAbility(
                {
                    "name": "Seething Spirit",
                    "abilityType": AbilityType.ACTIVE_ABILITY,
                    "onceUsedPerTurn": True,
                    "text": "Once during your turn, you may attach a Basic Energy card from your discard pile to 1 of your Pokemon.",
                }
            )
        ]
        self.attacks = [
            Attack(
                {
                    "name": "Smolder-sault",
                    "damage": 200,
                    "cost": [CardType.FIRE, CardType.COLORLESS],
                    "text": "During your next turn, this Pokemon can't attack.",
                }
            )
        ]

    def get_actions(self, state):
        actions = []
        player = current_player(state)
        if self.position == PokemonPosition.ACTIVE and not _is_all_attacks_locked(self, state):
            for atk in self.attacks:
                if check_energy(list(atk.cost), list(self.energy)):
                    for tgt in opponent_active(state):
                        actions.append(AttackAction(state.turn, self, atk, tgt))
        has_e = any(c.superType == SuperType.ENERGY and c.energyType == EnergyType.BASIC for c in player.discard)
        if not self.abilityUsed and has_e:
            actions.append(UseAbilityAction(state.turn, self, self.ability[0]))
        return actions

    def reduce_action(self, action, state):
        if isinstance(action, EvolvePokemonAction):
            ptcg_reducer.reduce_evolve_pokemon_action(action, state)
        elif isinstance(action, UseAbilityAction):
            player = current_player(state)
            energies = [c for c in player.discard if c.superType == SuperType.ENERGY and c.energyType == EnergyType.BASIC]
            all_mons = current_all_pokemon(state)
            if energies and all_mons:
                e_spec = choose_card_actions(
                    player.id,
                    player.id,
                    1,
                    1,
                    energies,
                    indexed=True,
                    tips="Seething Spirit: Choose 1 Basic Energy from your discard pile.",
                    source=self,
                )
                e_card = (yield from reduce_choose_card_actions(e_spec, state))[0]
                t_spec = choose_card_actions(
                    player.id,
                    player.id,
                    1,
                    1,
                    all_mons,
                    indexed=True,
                    tips=f"Seething Spirit: Choose 1 of your Pokemon to attach {e_card.name} to.",
                    source=self,
                )
                tgt = (yield from reduce_choose_card_actions(t_spec, state))[0]
                tgt.energy.extend(e_card.provides)
                dst_pos = CardPosition.ACTIVE_ATTACHMENT if tgt.cardPosition == CardPosition.ACTIVE else CardPosition.BENCH_ATTACHMENT
                ptcg_utils.move_cards(e_card, (player.id, CardPosition.DISCARD), (player.id, dst_pos, tgt.index), state)
            self.abilityUsed = True
        elif isinstance(action, AttackAction):
            player = current_player(state)
            yield from reduce_attack_action(action, state, auto_end_turn=False)
            yield from trigger_powerglass_if_equipped(self, player, state)
            ptcg_utils.next_turn(state)
            if self in player.active:
                _set_all_attacks_lock(self, state)


class TWM039ChiYu(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TWM"
        self.number = "039"
        self.id = "TWM-039"
        self.name = "Chi-Yu"
        self.hp = 110
        self.max_hp = 110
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
        self.attacks = [
            Attack({"name": "Allure", "damage": 0, "cost": [CardType.COLORLESS], "text": "Draw 2 cards."}),
            Attack({"name": "Ground Melter", "damage": 60, "cost": [CardType.FIRE, CardType.COLORLESS], "text": "If a Stadium is in play, this attack does 60 more damage. Then, discard that Stadium."}),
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
            if action.attack.name == "Allure":
                draw_n = min(2, len(player.left))
                if draw_n > 0:
                    ptcg_utils.move_cards(player.left[:draw_n], (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
                yield from trigger_powerglass_if_equipped(self, player, state)
                ptcg_utils.next_turn(state)
            elif action.attack.name == "Ground Melter":
                had_stad = bool(state.stadium)
                dyn = Attack({"name": "Ground Melter", "damage": 120 if had_stad else 60, "cost": list(action.attack.cost), "text": action.attack.text})
                yield from reduce_attack_action(AttackAction(state.turn, self, dyn, action.target), state, auto_end_turn=False)
                if state.stadium:
                    st_card = state.stadium[0]
                    res = st_card.reduce_action(DiscardStadiumAction(st_card.playedFrom, st_card), state)
                    if inspect.isgenerator(res):
                        yield from res
                yield from trigger_powerglass_if_equipped(self, player, state)
                ptcg_utils.next_turn(state)
            else:
                yield from reduce_attack_action(action, state)


class MEG125RareCandyFixed(ItemCard):
    """Fixed Rare Candy: resolves Basic -> Stage 1 -> Stage 2 dynamically and enforces firstTurn/firstTurnPlayed."""

    def __init__(self) -> None:
        super().__init__()
        self.set_name = "MEG"
        self.number = "125"
        self.id = "MEG-125"
        self.name = "Rare Candy"
        self.cardType = CardType.NONE
        self.text = "Evolve 1 of your Basic Pokemon in play directly into a Stage 2 Pokemon from your hand. Can't be used on your first turn or on a Basic played this turn."

    @staticmethod
    def _eligible_pairs(player, state) -> list[tuple[PokemonCard, PokemonCard]]:
        if player.firstTurn:
            return []
        s2_map = _build_stage2_basic_map()
        pairs: list[tuple[PokemonCard, PokemonCard]] = []
        board_basics = [
            m
            for m in current_all_pokemon(state)
            if m.stage == Stage.BASIC and not getattr(m, "firstTurnPlayed", False)
        ]
        for hcard in player.hand:
            if not (isinstance(hcard, PokemonCard) and hcard.stage == Stage.STAGE_2):
                continue
            valid_basics = s2_map.get(hcard.name, set()) | set(getattr(hcard, "evolveFrom", []))
            for bmon in board_basics:
                if bmon.name in valid_basics:
                    pairs.append((hcard, bmon))
        return pairs

    def get_actions(self, state):
        player = current_player(state)
        if self._eligible_pairs(player, state):
            return [UseItemAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseItemAction):
            return
        player = current_player(state)
        pairs = self._eligible_pairs(player, state)
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        if not pairs:
            return

        s2_choices: list[PokemonCard] = []
        for s2, _ in pairs:
            if s2 not in s2_choices:
                s2_choices.append(s2)

        s2_spec = choose_card_actions(
            player.id,
            player.id,
            1,
            1,
            s2_choices,
            indexed=True,
            tips="Rare Candy: Choose a Stage 2 Pokemon in your hand.",
            source=self,
        )
        chosen_s2 = (yield from reduce_choose_card_actions(s2_spec, state))[0]

        b_choices: list[PokemonCard] = []
        for s2, bmon in pairs:
            if s2 is chosen_s2 and bmon not in b_choices:
                b_choices.append(bmon)

        b_spec = choose_card_actions(
            player.id,
            player.id,
            1,
            1,
            b_choices,
            indexed=True,
            tips=f"Rare Candy: Choose a Basic Pokemon in play to evolve into {chosen_s2.name}.",
            source=self,
        )
        chosen_basic = (yield from reduce_choose_card_actions(b_spec, state))[0]

        res = chosen_s2.reduce_action(EvolvePokemonAction(player.id, chosen_s2, chosen_basic), state)
        if inspect.isgenerator(res):
            yield from res


# =========================================================================
# MEGA RAYQUAZA EX DECK CARDS
# =========================================================================

class DLR084MegaRayquazaEX(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DLR"
        self.number = "084"
        self.id = "DLR-084"
        self.name = "Mega Rayquaza ex"
        self.hp = 280
        self.max_hp = 280
        self.pokemonType = PokemonType.EX
        self.pokemonRule = PokemonRule.NONE
        self.is_mega_ex = True
        self.stage = Stage.BASIC
        self.cardType = CardType.COLORLESS
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.LIGHTNING]
        self.resistance = [CardType.FIGHTING]
        self.prize = 3
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.ability = [
            InstantAbility(
                {
                    "name": "Ruler's Roar",
                    "abilityType": AbilityType.INSTANT_ABILITY,
                    "onceUsedPerTurn": False,
                    "text": "Once during your turn, when you play this Pokemon from your hand onto your Bench, look at the top 4 cards of your deck and attach a Basic Energy card you find there to this Pokemon. Shuffle the other cards and put them on the bottom of your deck.",
                }
            )
        ]
        self.attacks = [
            Attack(
                {
                    "name": "Storm Emerald",
                    "damage": 50,
                    "cost": [CardType.FIRE, CardType.LIGHTNING, CardType.COLORLESS],
                    "text": "This attack does 50 damage for each Fire Energy and each Lightning Energy attached to all of your Pokemon.",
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
            player = current_player(state)
            if (
                action.position == PokemonPosition.BENCH
                and self in player.bench
                and not is_pokemon_ability_suppressed(self, state)
                and not player.onceUsedTurn.get("Ruler's Roar", False)
                and player.left
            ):
                top4 = list(player.left[: min(4, len(player.left))])
                for c in top4:
                    player.left.remove(c)
                basic_es = [c for c in top4 if c.superType == SuperType.ENERGY and c.energyType == EnergyType.BASIC]
                attached = None
                if basic_es:
                    p_spec = choose_card_actions(
                        player.id,
                        player.id,
                        0,
                        1,
                        basic_es,
                        indexed=True,
                        tips="Ruler's Roar: Choose up to 1 Basic Energy from top 4 cards to attach to Mega Rayquaza ex.",
                        source=self,
                    )
                    chosen = yield from reduce_choose_card_actions(p_spec, state)
                    if chosen:
                        e_card = chosen[0]
                        self.energy.extend(e_card.provides)
                        e_card.cardPosition = CardPosition.BENCH_ATTACHMENT
                        e_card.index = self.index
                        self.attachment.append(e_card)
                        attached = e_card
                leftovers = [c for c in top4 if c is not attached]
                shuffle_cards(leftovers, state)
                player.left.extend(leftovers)
                for idx, c in enumerate(player.left, 1):
                    c.cardPosition = CardPosition.LEFT
                    c.index = idx
                player.onceUsedTurn["Ruler's Roar"] = True
        elif isinstance(action, AttackAction):
            fl_count = sum(
                1
                for mon in current_all_pokemon(state)
                for et in getattr(mon, "energy", [])
                if et in (CardType.FIRE, CardType.LIGHTNING)
            )
            dyn = Attack({"name": "Storm Emerald", "damage": 50 * fl_count, "cost": list(action.attack.cost), "text": action.attack.text})
            yield from reduce_attack_action(AttackAction(state.turn, self, dyn, action.target), state)


class DRI039EthansHoOhEX(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "039"
        self.id = "DRI-039"
        self.name = "Ethan's Ho-Oh ex"
        self.hp = 230
        self.max_hp = 230
        self.pokemonType = PokemonType.EX
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.FIRE
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.WATER]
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
                    "name": "Golden Flame",
                    "abilityType": AbilityType.ACTIVE_ABILITY,
                    "onceUsedPerTurn": True,
                    "text": "Once during your turn, you may attach up to 2 Basic Fire Energy cards from your hand to 1 of your Benched Ethan's Pokemon.",
                }
            )
        ]
        self.attacks = [
            Attack(
                {
                    "name": "Shining Feathers",
                    "damage": 160,
                    "cost": [CardType.FIRE, CardType.FIRE, CardType.FIRE, CardType.FIRE],
                    "text": "Heal 50 damage from each of your Pokemon.",
                }
            )
        ]

    @staticmethod
    def _hand_fire(player) -> list[EnergyCard]:
        return [
            c
            for c in player.hand
            if c.superType == SuperType.ENERGY and c.energyType == EnergyType.BASIC and c.cardType == CardType.FIRE
        ]

    @staticmethod
    def _benched_ethans(player) -> list[PokemonCard]:
        return [m for m in player.bench if str(getattr(m, "name", "")).startswith("Ethan's ")]

    def get_actions(self, state):
        actions = []
        player = current_player(state)
        if self.position == PokemonPosition.ACTIVE and not _is_all_attacks_locked(self, state):
            for atk in self.attacks:
                if check_energy(list(atk.cost), list(self.energy)):
                    for tgt in opponent_active(state):
                        actions.append(AttackAction(state.turn, self, atk, tgt))
        if not self.abilityUsed and self._hand_fire(player) and self._benched_ethans(player):
            actions.append(UseAbilityAction(state.turn, self, self.ability[0]))
        return actions

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
        elif isinstance(action, UseAbilityAction):
            player = current_player(state)
            fires = self._hand_fire(player)
            targets = self._benched_ethans(player)
            if fires and targets:
                t_spec = choose_card_actions(
                    player.id,
                    player.id,
                    1,
                    1,
                    targets,
                    indexed=True,
                    tips="Golden Flame: Choose 1 Benched Ethan's Pokemon.",
                    source=self,
                )
                tgt = (yield from reduce_choose_card_actions(t_spec, state))[0]
                e_spec = choose_card_actions(
                    player.id,
                    player.id,
                    1,
                    min(2, len(fires)),
                    fires,
                    indexed=True,
                    tips=f"Golden Flame: Choose up to 2 Basic Fire Energy from hand to attach to {tgt.name}.",
                    source=self,
                )
                chosen_es = yield from reduce_choose_card_actions(e_spec, state)
                for e_card in chosen_es:
                    if e_card in player.hand and tgt in player.bench:
                        tgt.energy.extend(e_card.provides)
                        ptcg_utils.move_cards(
                            e_card,
                            (player.id, CardPosition.HAND),
                            (player.id, CardPosition.BENCH_ATTACHMENT, tgt.index),
                            state,
                        )
            self.abilityUsed = True
        elif isinstance(action, AttackAction):
            player = current_player(state)
            yield from reduce_attack_action(action, state, auto_end_turn=False)
            for mon in list(player.active) + list(player.bench):
                mon.hp = min(pokemon_max_hp(mon), int(mon.hp) + 50)
            yield from trigger_powerglass_if_equipped(self, player, state)
            ptcg_utils.next_turn(state)


class TWM077IronThornsEX(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TWM"
        self.number = "077"
        self.id = "TWM-077"
        self.name = "Iron Thorns ex"
        self.hp = 230
        self.max_hp = 230
        self.pokemonType = PokemonType.EX
        self.pokemonRule = getattr(PokemonRule, "FUTURE", PokemonRule.NONE)
        self.is_future = True
        self.suppresses_rulebox_abilities = True
        self.stage = Stage.BASIC
        self.cardType = CardType.LIGHTNING
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS]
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
                    "name": "Initialization",
                    "abilityType": AbilityType.PASSIVE_ABILITY,
                    "abilityTrigger": AbilityTrigger.ATTACKED,
                    "onceUsedPerTurn": False,
                    "text": "As long as this Pokemon is in the Active Spot, Pokemon with a Rule Box in play (both yours and your opponent's) have no Abilities, except for Future Pokemon.",
                }
            )
        ]
        self.attacks = [
            Attack(
                {
                    "name": "Volt Cyclone",
                    "damage": 140,
                    "cost": [CardType.LIGHTNING, CardType.COLORLESS, CardType.COLORLESS],
                    "text": "Move an Energy from this Pokemon to 1 of your Benched Pokemon.",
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
            attached_e = [c for c in list(self.attachment) if isinstance(c, EnergyCard)]
            if self in player.active and attached_e and player.bench:
                e_spec = choose_card_actions(
                    player.id,
                    player.id,
                    1,
                    1,
                    attached_e,
                    indexed=True,
                    tips="Volt Cyclone: Choose 1 Energy on Iron Thorns ex to move to a Benched Pokemon.",
                    source=self,
                )
                e_card = (yield from reduce_choose_card_actions(e_spec, state))[0]
                t_spec = choose_card_actions(
                    player.id,
                    player.id,
                    1,
                    1,
                    list(player.bench),
                    indexed=True,
                    tips=f"Volt Cyclone: Choose a Benched Pokemon to move {e_card.name} to.",
                    source=self,
                )
                tgt = (yield from reduce_choose_card_actions(t_spec, state))[0]
                ptcg_utils.move_cards(
                    e_card,
                    (player.id, CardPosition.ACTIVE_ATTACHMENT, self.index),
                    (player.id, CardPosition.BENCH_ATTACHMENT, tgt.index),
                    state,
                )
                for et in e_card.provides:
                    if et in self.energy:
                        self.energy.remove(et)
                tgt.energy.extend(e_card.provides)
            yield from trigger_powerglass_if_equipped(self, player, state)
            ptcg_utils.next_turn(state)


class DLR090AdventureLantern(ItemCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DLR"
        self.number = "090"
        self.id = "DLR-090"
        self.name = "Adventure Lantern"
        self.cardType = CardType.NONE
        self.text = "Search your deck for a Basic Fire Energy card and a Basic Lightning Energy card, reveal them, and put them into your hand. Then, shuffle your deck."

    def get_actions(self, state):
        if len(current_player(state).left) > 0:
            return [UseItemAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseItemAction):
            return
        player = current_player(state)
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        for etype, label in ((CardType.FIRE, "Basic Fire Energy"), (CardType.LIGHTNING, "Basic Lightning Energy")):
            cands = [
                c
                for c in player.left
                if c.superType == SuperType.ENERGY and c.energyType == EnergyType.BASIC and c.cardType == etype
            ]
            if cands:
                p_spec = choose_card_actions(
                    player.id,
                    player.id,
                    0,
                    1,
                    cands,
                    tips=f"Adventure Lantern: Choose up to 1 {label} from your deck.",
                    source=self,
                )
                chosen = yield from reduce_choose_card_actions(p_spec, state)
                if chosen and chosen[0] in player.left:
                    ptcg_utils.move_cards(chosen[0], (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
        shuffle_cards(player.left, state)


class PFL086Blowtorch(ItemCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "PFL"
        self.number = "086"
        self.id = "PFL-086"
        self.name = "Blowtorch"
        self.cardType = CardType.NONE
        self.text = "Discard a Basic Fire Energy card from your hand. Discard a Pokemon Tool or Special Energy card from 1 of your opponent's Pokemon, or discard a Stadium in play."

    @staticmethod
    def _hand_fire(player) -> list[EnergyCard]:
        return [
            c
            for c in player.hand
            if c.superType == SuperType.ENERGY and c.energyType == EnergyType.BASIC and c.cardType == CardType.FIRE
        ]

    @staticmethod
    def _board_targets(state) -> list[Card]:
        opp = opponent_player(state)
        targets: list[Card] = []
        for mon in list(opp.active) + list(opp.bench):
            for att in list(mon.attachment):
                if isinstance(att, ToolCard) or (
                    isinstance(att, EnergyCard) and att.energyType == EnergyType.SPECIAL
                ):
                    targets.append(att)
        targets.extend(list(state.stadium))
        return targets

    def get_actions(self, state):
        player = current_player(state)
        if self._hand_fire(player) and self._board_targets(state):
            return [UseItemAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseItemAction):
            return
        player = current_player(state)
        opp = opponent_player(state)
        fires = self._hand_fire(player)
        if not fires:
            return
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)

        f_spec = choose_card_actions(
            player.id,
            player.id,
            1,
            1,
            fires,
            indexed=True,
            tips="Blowtorch: Discard 1 Basic Fire Energy from your hand.",
            source=self,
        )
        f_card = (yield from reduce_choose_card_actions(f_spec, state))[0]
        if f_card in player.hand:
            ptcg_utils.move_cards(f_card, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)

        targets = self._board_targets(state)
        if not targets:
            return
        t_spec = choose_card_actions(
            player.id,
            opp.id,
            1,
            1,
            targets,
            indexed=True,
            tips="Blowtorch: Choose 1 opponent Tool, Special Energy, or Stadium in play to discard.",
            source=self,
        )
        picked = (yield from reduce_choose_card_actions(t_spec, state))[0]
        if picked in state.stadium:
            res = picked.reduce_action(DiscardStadiumAction(picked.playedFrom, picked), state)
            if inspect.isgenerator(res):
                yield from res
            return

        for mon in list(opp.active) + list(opp.bench):
            if picked in mon.attachment:
                src_pos = CardPosition.ACTIVE_ATTACHMENT if mon.cardPosition == CardPosition.ACTIVE else CardPosition.BENCH_ATTACHMENT
                hp_loss = int(getattr(picked, "hp_bonus", 0))
                if getattr(mon, "cardType", None) == CardType.GRASS:
                    hp_loss += int(getattr(picked, "grass_hp_bonus", 0))
                if str(getattr(mon, "name", "")).startswith("Cynthia's "):
                    hp_loss += int(getattr(picked, "cynthia_hp_bonus", 0))
                ptcg_utils.move_cards(picked, (opp.id, src_pos, mon.index), (opp.id, CardPosition.DISCARD), state)
                if isinstance(picked, EnergyCard):
                    for et in picked.provides:
                        if et in mon.energy:
                            mon.energy.remove(et)
                if isinstance(picked, ToolCard):
                    picked.hasAttached = False
                    picked.attachedTo = None
                if hp_loss > 0:
                    dmg_on = max(0, pokemon_max_hp(mon) - int(mon.hp))
                    mon.max_hp = max(10, pokemon_max_hp(mon) - hp_loss)
                    mon.hp = mon.max_hp - dmg_on
                    if mon.hp <= 0:
                        yield from _handle_knockout(mon, player, opp, state)
                break


class DLR094LegendaryPyroductLeft(StadiumCard):
    """Legendary Pyroduct (DLR 094 Left Half): combines with DLR-095 Right Half to suppress Evolution Pokemon Abilities."""

    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DLR"
        self.number = "094"
        self.id = "DLR-094"
        self.name = "Legendary Pyroduct"
        self.cardType = CardType.NONE
        self.suppresses_evolution_abilities = True
        self.pyroduct_half = "left"
        self.playedFrom = None
        self._paired_half = None
        self.text = "Evolution Pokemon in play (both yours and your opponent's) have no Abilities. Must combine DLR 94 and DLR 95 from hand."

    def get_actions(self, state):
        player = current_player(state)
        has_right = any(getattr(c, "id", "") == "DLR-095" for c in player.hand)
        if (
            not player.stadiumPlayedTurn
            and self in player.hand
            and has_right
            and not any(s.name == self.name for s in state.stadium)
        ):
            return [PutStadiumAction(player.id, self)]
        return []

    def reduce_action(self, action, state):
        player = current_player(state)
        if isinstance(action, PutStadiumAction):
            partner = next((c for c in player.hand if getattr(c, "id", "") == "DLR-095"), None)
            if partner is None:
                return
            if state.stadium:
                old_stadium = state.stadium[0]
                res = old_stadium.reduce_action(
                    DiscardStadiumAction(old_stadium.playedFrom, old_stadium), state
                )
                if inspect.isgenerator(res):
                    yield from res
            self.playedFrom = player.id
            player.stadiumPlayedTurn = True
            # Remove partner right half from hand and store on this combined Stadium
            player.hand.remove(partner)
            for idx, c in enumerate(player.hand, 1):
                c.index = idx
            partner.cardPosition = CardPosition.STADIUM
            partner.playedFrom = player.id
            self._paired_half = partner
            ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (None, CardPosition.STADIUM), state)
            sync_meganium_wild_growth(state)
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
            if self._paired_half is not None:
                discard_card(owner, self._paired_half)
                self._paired_half = None
            sync_meganium_wild_growth(state)


class DLR095LegendaryPyroductRight(StadiumCard):
    """Legendary Pyroduct (DLR 095 Right Half): played automatically alongside DLR-094 Left Half."""

    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DLR"
        self.number = "095"
        self.id = "DLR-095"
        self.name = "Legendary Pyroduct"
        self.cardType = CardType.NONE
        self.suppresses_evolution_abilities = True
        self.pyroduct_half = "right"
        self.playedFrom = None
        self.text = "Evolution Pokemon in play (both yours and your opponent's) have no Abilities. Must combine DLR 94 and DLR 95 from hand."

    def get_actions(self, state):
        # Play action is surfaced once by DLR-094 Left Half whenever both halves are in hand.
        return []

    def reduce_action(self, action, state):
        return None
