from __future__ import annotations

import inspect

import ptcg.core.reducer as ptcg_reducer
import ptcg.utils.utils as ptcg_utils
from ptcg.core.ability import ActiveAbility, PassiveAbility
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
)
from ptcg.core.enums import (
    AbilityTrigger,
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
    reduce_choose_card_actions,
    reduce_recoil_damage,
)
from ptcg.utils.utils import (
    check_energy,
    current_all_pokemon,
    current_player,
    discard_card,
    opponent_active,
    opponent_player,
    shuffle_cards,
)
from src.cards.engine_cards.stage2_batch3 import pokemon_max_hp
from src.cards.engine_cards.stage4_batch2 import (
    _is_bench_protected_from_attack_damage,
    trigger_powerglass_if_equipped,
)
from src.cards.engine_cards.stage4_nzoroark import _is_all_attacks_locked


def has_watchtower_in_play(state) -> bool:
    return any(getattr(s, "suppresses_colorless_abilities", False) for s in getattr(state, "stadium", []))


def has_forest_of_vitality(state) -> bool:
    return any(getattr(s, "enables_grass_fast_evolve", False) for s in getattr(state, "stadium", []))


def has_festival_grounds(state) -> bool:
    return any(getattr(s, "prevents_status_with_energy", False) for s in getattr(state, "stadium", []))


def sync_meganium_wild_growth(state) -> None:
    """Keep Basic Grass Energy provides & pokemon.energy synced with Meganium's Wild Growth."""
    for pl in (state.player1, state.player2):
        evo_locked = any(
            getattr(s, "suppresses_evolution_abilities", False) for s in getattr(state, "stadium", [])
        )
        has_meg = (not evo_locked) and any(
            getattr(m, "doubles_basic_grass", False)
            for m in list(pl.active) + list(pl.bench)
        )
        for mon in list(pl.active) + list(pl.bench):
            changed = False
            for att in getattr(mon, "attachment", []):
                if (
                    isinstance(att, EnergyCard)
                    and att.energyType == EnergyType.BASIC
                    and att.cardType == CardType.GRASS
                ):
                    desired = [CardType.GRASS, CardType.GRASS] if has_meg else [CardType.GRASS]
                    if list(att.provides) != desired:
                        att.provides = list(desired)
                        changed = True
            if changed:
                rebuilt = []
                for att in mon.attachment:
                    if isinstance(att, EnergyCard):
                        rebuilt.extend(att.provides)
                mon.energy = rebuilt
        # Reset any Basic Grass Energy sitting in non-board zones back to single {G}
        for zone in (pl.hand, pl.left, pl.discard, pl.prize):
            for card in zone:
                if (
                    isinstance(card, EnergyCard)
                    and card.energyType == EnergyType.BASIC
                    and card.cardType == CardType.GRASS
                    and len(card.provides) != 1
                ):
                    card.provides = [CardType.GRASS]


def sync_festival_grounds_status(state) -> None:
    if not has_festival_grounds(state):
        return
    for pl in (state.player1, state.player2):
        for mon in list(pl.active) + list(pl.bench):
            if mon.energy:
                if hasattr(mon, "specialConditions"):
                    mon.specialConditions.clear()
                mon._is_poisoned = False


class _ModeChoice(Card):
    def __init__(self, mode_key: str, label: str) -> None:
        super().__init__()
        self.mode_key = mode_key
        self.id = f"MODE-{mode_key}"
        self.name = label

    def get_actions(self, state):
        return []

    def reduce_action(self, action, state):
        return None


# =========================================================================
# MEGA EXCADRILL EX DECK CARDS
# =========================================================================

class TEF113Beldum(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TEF"
        self.number = "113"
        self.id = "TEF-113"
        self.name = "Beldum"
        self.hp = 70
        self.max_hp = 70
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
        self.attacks = [
            Attack({"name": "Dig Claws", "damage": 10, "cost": [CardType.METAL], "text": ""}),
            Attack({"name": "Iron Tackle", "damage": 50, "cost": [CardType.METAL, CardType.COLORLESS, CardType.COLORLESS], "text": "This Pokemon also does 10 damage to itself."}),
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
            if action.attack.name == "Iron Tackle":
                player = current_player(state)
                yield from reduce_attack_action(action, state, auto_end_turn=False)
                if self in player.active:
                    yield from reduce_recoil_damage(self, 10, state)
                yield from trigger_powerglass_if_equipped(self, player, state)
                ptcg_utils.next_turn(state)
            else:
                yield from reduce_attack_action(action, state)


class TEF114Metang(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TEF"
        self.number = "114"
        self.id = "TEF-114"
        self.name = "Metang"
        self.hp = 100
        self.max_hp = 100
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.STAGE_1
        self.cardType = CardType.METAL
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.FIRE]
        self.resistance = [CardType.GRASS]
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Beldum"]
        self.evolved = []
        self.abilityUsed = False
        self.ability = [
            ActiveAbility(
                {
                    "name": "Metal Maker",
                    "abilityType": AbilityType.ACTIVE_ABILITY,
                    "onceUsedPerTurn": True,
                    "text": "Once during your turn, you may look at the top 4 cards of your deck and attach any number of Basic Metal Energy cards you find there to your Pokemon in any way you like. Shuffle the other cards and put them on the bottom of your deck.",
                }
            )
        ]
        self.attacks = [
            Attack({"name": "Beam", "damage": 60, "cost": [CardType.METAL, CardType.COLORLESS, CardType.COLORLESS], "text": ""})
        ]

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
            top4 = list(player.left[: min(4, len(player.left))])
            for c in top4:
                player.left.remove(c)
            metal_es = [
                c
                for c in top4
                if c.superType == SuperType.ENERGY
                and c.energyType == EnergyType.BASIC
                and c.cardType == CardType.METAL
            ]
            other_cards = [c for c in top4 if c not in metal_es]
            all_mons = current_all_pokemon(state)
            attached = set()
            if metal_es and all_mons:
                pick_spec = choose_card_actions(
                    player.id,
                    player.id,
                    0,
                    len(metal_es),
                    metal_es,
                    indexed=True,
                    tips=f"Metal Maker: Choose up to {len(metal_es)} Basic Metal Energy from top 4 cards to attach.",
                    source=self,
                )
                chosen_es = yield from reduce_choose_card_actions(pick_spec, state)
                for e_card in chosen_es:
                    t_spec = choose_card_actions(
                        player.id,
                        player.id,
                        1,
                        1,
                        all_mons,
                        indexed=True,
                        tips=f"Metal Maker: Choose a Pokemon to attach {e_card.name} to.",
                        source=self,
                    )
                    tgt = (yield from reduce_choose_card_actions(t_spec, state))[0]
                    tgt.energy.extend(e_card.provides)
                    e_card.cardPosition = (
                        CardPosition.ACTIVE_ATTACHMENT
                        if tgt.cardPosition == CardPosition.ACTIVE
                        else CardPosition.BENCH_ATTACHMENT
                    )
                    e_card.index = tgt.index
                    tgt.attachment.append(e_card)
                    attached.add(e_card)
            leftovers = [c for c in metal_es if c not in attached] + other_cards
            shuffle_cards(leftovers, state)
            player.left.extend(leftovers)
            for idx, c in enumerate(player.left, 1):
                c.cardPosition = CardPosition.LEFT
                c.index = idx
            self.abilityUsed = True


class PBL046Drilbur(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "PBL"
        self.number = "046"
        self.id = "PBL-046"
        self.name = "Drilbur"
        self.hp = 70
        self.max_hp = 70
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.FIGHTING
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.GRASS]
        self.resistance = []
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.attacks = [
            Attack({"name": "Call for Family", "damage": 0, "cost": [CardType.COLORLESS], "text": "Search your deck for up to 2 Basic Pokemon and put them onto your Bench. Then, shuffle your deck."}),
            Attack({"name": "Dig Claws", "damage": 50, "cost": [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS], "text": ""}),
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
            if action.attack.name == "Call for Family":
                player = current_player(state)
                free_slots = max(0, int(getattr(player, "benchSize", 5)) - len(player.bench))
                basics = [c for c in player.left if isinstance(c, PokemonCard) and c.stage == Stage.BASIC]
                if free_slots > 0 and basics:
                    max_pick = min(2, free_slots, len(basics))
                    p_spec = choose_card_actions(
                        player.id,
                        player.id,
                        0,
                        max_pick,
                        basics,
                        tips=f"Call for Family: Choose up to {max_pick} Basic Pokemon to put onto your Bench.",
                        source=self,
                    )
                    chosen = yield from reduce_choose_card_actions(p_spec, state)
                    for mon in chosen:
                        if mon in player.left and len(player.bench) < int(getattr(player, "benchSize", 5)):
                            mon.position = PokemonPosition.BENCH
                            ptcg_utils.move_cards(mon, (player.id, CardPosition.LEFT), (player.id, CardPosition.BENCH), state)
                shuffle_cards(player.left, state)
                yield from trigger_powerglass_if_equipped(self, player, state)
                ptcg_utils.next_turn(state)
            else:
                yield from reduce_attack_action(action, state)


class PBL065MegaExcadrillEX(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "PBL"
        self.number = "065"
        self.id = "PBL-065"
        self.name = "Mega Excadrill ex"
        self.hp = 340
        self.max_hp = 340
        self.pokemonType = PokemonType.EX
        self.pokemonRule = PokemonRule.NONE
        self.is_mega_ex = True
        self.stage = Stage.STAGE_1
        self.cardType = CardType.METAL
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.FIRE]
        self.resistance = [CardType.GRASS]
        self.prize = 3
        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Drilbur"]
        self.evolved = []
        self.attacks = [
            Attack({"name": "Undermine", "damage": 90, "cost": [CardType.METAL, CardType.METAL], "text": "Discard the top 2 cards of your opponent's deck."}),
            Attack({"name": "Maximum Drilling", "damage": 200, "cost": [CardType.METAL, CardType.METAL, CardType.METAL], "text": "If this Pokemon has at least 2 extra Energy attached (in addition to this attack's cost), this attack does 130 more damage."}),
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
            opponent = opponent_player(state)
            if action.attack.name == "Undermine":
                yield from reduce_attack_action(action, state, auto_end_turn=False)
                mill_n = min(2, len(opponent.left))
                if mill_n > 0:
                    ptcg_utils.move_cards(
                        opponent.left[:mill_n],
                        (opponent.id, CardPosition.LEFT),
                        (opponent.id, CardPosition.DISCARD),
                        state,
                    )
                yield from trigger_powerglass_if_equipped(self, player, state)
                ptcg_utils.next_turn(state)
            elif action.attack.name == "Maximum Drilling":
                dmg = 330 if len(self.energy) >= 5 else 200
                dyn = Attack({"name": "Maximum Drilling", "damage": dmg, "cost": list(action.attack.cost), "text": action.attack.text})
                yield from reduce_attack_action(AttackAction(state.turn, self, dyn, action.target), state)
            else:
                yield from reduce_attack_action(action, state)


class BLK067GenesectEX(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "BLK"
        self.number = "067"
        self.id = "BLK-067"
        self.name = "Genesect ex"
        self.hp = 220
        self.max_hp = 220
        self.pokemonType = PokemonType.EX
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.METAL
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.FIRE]
        self.resistance = [CardType.GRASS]
        self.prize = 2
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.abilityUsed = False
        self.ability = [
            ActiveAbility(
                {
                    "name": "Metallic Signal",
                    "abilityType": AbilityType.ACTIVE_ABILITY,
                    "onceUsedPerTurn": True,
                    "text": "Once during your turn, you may search your deck for up to 2 Evolution Metal Pokemon, reveal them, and put them into your hand. Then, shuffle your deck.",
                }
            )
        ]
        self.attacks = [
            Attack({"name": "Protect Charge", "damage": 150, "cost": [CardType.METAL, CardType.METAL, CardType.COLORLESS], "text": "During your opponent's next turn, this Pokemon takes 30 less damage from attacks."})
        ]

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
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
        elif isinstance(action, UseAbilityAction):
            player = current_player(state)
            evos = [
                c
                for c in player.left
                if isinstance(c, PokemonCard)
                and c.stage != Stage.BASIC
                and c.cardType == CardType.METAL
            ]
            if evos:
                p_spec = choose_card_actions(
                    player.id,
                    player.id,
                    0,
                    min(2, len(evos)),
                    evos,
                    tips="Metallic Signal: Choose up to 2 Evolution Metal Pokemon to put into your hand.",
                    source=self,
                )
                chosen = yield from reduce_choose_card_actions(p_spec, state)
                for card in chosen:
                    if card in player.left:
                        ptcg_utils.move_cards(card, (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
            shuffle_cards(player.left, state)
            self.abilityUsed = True
        elif isinstance(action, AttackAction):
            player = current_player(state)
            yield from reduce_attack_action(action, state, auto_end_turn=False)
            yield from trigger_powerglass_if_equipped(self, player, state)
            ptcg_utils.next_turn(state)
            if self in player.active:
                self._protect_turn = state.turn_number
                self._protect_amount = 30


class JTG146BrocksScouting(SupporterCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "JTG"
        self.number = "146"
        self.id = "JTG-146"
        self.name = "Brock's Scouting"
        self.cardType = CardType.NONE
        self.text = "Search your deck for up to 2 Basic Pokemon or 1 Evolution Pokemon, reveal them, and put them into your hand. Then, shuffle your deck."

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
        basics = [c for c in player.left if isinstance(c, PokemonCard) and c.stage == Stage.BASIC]
        evos = [c for c in player.left if isinstance(c, PokemonCard) and c.stage != Stage.BASIC]

        mode = None
        if basics and evos:
            m_spec = choose_card_actions(
                player.id,
                player.id,
                1,
                1,
                [_ModeChoice("basic", "Search up to 2 Basic Pokemon"), _ModeChoice("evo", "Search 1 Evolution Pokemon")],
                indexed=False,
                tips="Brock's Scouting: Choose Basic (up to 2) or Evolution (1).",
                source=self,
            )
            mode = (yield from reduce_choose_card_actions(m_spec, state))[0].mode_key
        elif basics:
            mode = "basic"
        elif evos:
            mode = "evo"

        if mode == "basic" and basics:
            p_spec = choose_card_actions(
                player.id,
                player.id,
                0,
                min(2, len(basics)),
                basics,
                tips="Brock's Scouting: Choose up to 2 Basic Pokemon.",
                source=self,
            )
            chosen = yield from reduce_choose_card_actions(p_spec, state)
            for c in chosen:
                if c in player.left:
                    ptcg_utils.move_cards(c, (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
        elif mode == "evo" and evos:
            p_spec = choose_card_actions(
                player.id,
                player.id,
                0,
                1,
                evos,
                tips="Brock's Scouting: Choose up to 1 Evolution Pokemon.",
                source=self,
            )
            chosen = yield from reduce_choose_card_actions(p_spec, state)
            if chosen and chosen[0] in player.left:
                ptcg_utils.move_cards(chosen[0], (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
        shuffle_cards(player.left, state)


class DRI178TeamRocketsTransceiver(ItemCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "178"
        self.id = "DRI-178"
        self.name = "Team Rocket's Transceiver"
        self.cardType = CardType.NONE
        self.text = "Search your deck for a Supporter card that has 'Team Rocket' in its name, reveal it, and put it into your hand. Then, shuffle your deck."

    def get_actions(self, state):
        if len(current_player(state).left) > 0:
            return [UseItemAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseItemAction):
            return
        player = current_player(state)
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        cands = [
            c
            for c in player.left
            if isinstance(c, SupporterCard) and "team rocket" in str(getattr(c, "name", "")).lower()
        ]
        if cands:
            p_spec = choose_card_actions(
                player.id,
                player.id,
                0,
                1,
                cands,
                tips="Team Rocket's Transceiver: Choose up to 1 Team Rocket Supporter.",
                source=self,
            )
            chosen = yield from reduce_choose_card_actions(p_spec, state)
            if chosen and chosen[0] in player.left:
                ptcg_utils.move_cards(chosen[0], (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
        shuffle_cards(player.left, state)


class SVI186Pokegear30(ItemCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "SVI"
        self.number = "186"
        self.id = "SVI-186"
        self.name = "Pok\u00e9gear 3.0"
        self.cardType = CardType.NONE
        self.text = "Look at the top 7 cards of your deck. You may reveal a Supporter card you find there and put it into your hand. Shuffle the other cards back into your deck."

    def get_actions(self, state):
        if len(current_player(state).left) > 0:
            return [UseItemAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseItemAction):
            return
        player = current_player(state)
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        top7 = player.left[: min(7, len(player.left))]
        supps = [c for c in top7 if isinstance(c, SupporterCard)]
        if supps:
            p_spec = choose_card_actions(
                player.id,
                player.id,
                0,
                1,
                supps,
                tips="Pokegear 3.0: Choose up to 1 Supporter from the top 7 cards of your deck.",
                source=self,
            )
            chosen = yield from reduce_choose_card_actions(p_spec, state)
            if chosen and chosen[0] in player.left:
                ptcg_utils.move_cards(chosen[0], (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
        shuffle_cards(player.left, state)


class SSP185PreciousTrolley(ItemCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "SSP"
        self.number = "185"
        self.id = "SSP-185"
        self.name = "Precious Trolley"
        self.cardType = CardType.NONE
        self.text = "Search your deck for any number of Basic Pokemon and put them onto your Bench. Then, shuffle your deck."

    def get_actions(self, state):
        player = current_player(state)
        if len(player.left) > 0 and len(player.bench) < int(getattr(player, "benchSize", 5)):
            return [UseItemAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseItemAction):
            return
        player = current_player(state)
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        free_slots = max(0, int(getattr(player, "benchSize", 5)) - len(player.bench))
        basics = [c for c in player.left if isinstance(c, PokemonCard) and c.stage == Stage.BASIC]
        if free_slots > 0 and basics:
            max_pick = min(free_slots, len(basics))
            p_spec = choose_card_actions(
                player.id,
                player.id,
                0,
                max_pick,
                basics,
                tips=f"Precious Trolley: Choose up to {max_pick} Basic Pokemon to put onto your Bench.",
                source=self,
            )
            chosen = yield from reduce_choose_card_actions(p_spec, state)
            for mon in chosen:
                if mon in player.left and len(player.bench) < int(getattr(player, "benchSize", 5)):
                    mon.position = PokemonPosition.BENCH
                    ptcg_utils.move_cards(mon, (player.id, CardPosition.LEFT), (player.id, CardPosition.BENCH), state)
        shuffle_cards(player.left, state)


class DRI164EnergyRecycler(ItemCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "164"
        self.id = "DRI-164"
        self.name = "Energy Recycler"
        self.cardType = CardType.NONE
        self.text = "Shuffle up to 5 Basic Energy cards from your discard pile into your deck."

    def get_actions(self, state):
        player = current_player(state)
        if any(c.superType == SuperType.ENERGY and c.energyType == EnergyType.BASIC for c in player.discard):
            return [UseItemAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseItemAction):
            return
        player = current_player(state)
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        energies = [c for c in player.discard if c.superType == SuperType.ENERGY and c.energyType == EnergyType.BASIC]
        if energies:
            p_spec = choose_card_actions(
                player.id,
                player.id,
                1,
                min(5, len(energies)),
                energies,
                indexed=True,
                tips="Energy Recycler: Choose up to 5 Basic Energy cards from discard to shuffle into deck.",
                source=self,
            )
            chosen = yield from reduce_choose_card_actions(p_spec, state)
            for c in chosen:
                if c in player.discard:
                    ptcg_utils.move_cards(c, (player.id, CardPosition.DISCARD), (player.id, CardPosition.LEFT), state)
            shuffle_cards(player.left, state)


class DRI180TeamRocketsWatchtowerFixed(StadiumCard):
    """Real Team Rocket's Watchtower (DRI 180): Colorless Pokemon in play have no Abilities."""

    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "180"
        self.id = "DRI-180"
        self.name = "Team Rocket's Watchtower"
        self.cardType = CardType.NONE
        self.suppresses_colorless_abilities = True
        self.playedFrom = None
        self.text = "Colorless Pokemon in play (both yours and your opponent's) have no Abilities."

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


# =========================================================================
# CRUSTLE DECK CARDS
# =========================================================================

class DRI011Dwebble(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "011"
        self.id = "DRI-011"
        self.name = "Dwebble"
        self.hp = 70
        self.max_hp = 70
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
        self.attacks = [
            Attack({"name": "Ascension", "damage": 0, "cost": [CardType.COLORLESS], "text": "Search your deck for a card that evolves from this Pokemon and put it onto this Pokemon to evolve it. Then, shuffle your deck."})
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
            evos = [
                c
                for c in player.left
                if isinstance(c, PokemonCard) and self.name in getattr(c, "evolveFrom", [])
            ]
            if evos:
                p_spec = choose_card_actions(
                    player.id,
                    player.id,
                    0,
                    1,
                    evos,
                    tips="Ascension: Choose 1 Crustle from your deck to evolve Dwebble.",
                    source=self,
                )
                chosen = yield from reduce_choose_card_actions(p_spec, state)
                if chosen and chosen[0] in player.left:
                    evo = chosen[0]
                    # Move from deck -> hand briefly, then run standard evolve reducer
                    ptcg_utils.move_cards(evo, (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
                    ptcg_reducer.reduce_evolve_pokemon_action(EvolvePokemonAction(player.id, evo, self), state)
            shuffle_cards(player.left, state)
            yield from trigger_powerglass_if_equipped(player.active[0] if player.active else self, player, state)
            ptcg_utils.next_turn(state)


class DRI012Crustle(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "012"
        self.id = "DRI-012"
        self.name = "Crustle"
        self.hp = 150
        self.max_hp = 150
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
        self.evolveFrom = ["Dwebble"]
        self.evolved = []
        self.immune_to_ex_damage = True
        self.ability = [
            PassiveAbility(
                {
                    "name": "Mysterious Rock Inn",
                    "abilityType": AbilityType.PASSIVE_ABILITY,
                    "abilityTrigger": AbilityTrigger.ATTACKED,
                    "onceUsedPerTurn": False,
                    "text": "Prevent all damage done to this Pokemon by attacks from your opponent's Pokemon ex.",
                }
            )
        ]
        self.attacks = [
            Attack({"name": "Superb Scissors", "damage": 120, "cost": [CardType.GRASS, CardType.COLORLESS, CardType.COLORLESS], "text": "This attack's damage isn't affected by any effects on your opponent's Active Pokemon."})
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
            yield from reduce_attack_action(action, state)


class DLR080Azurill(PokemonCard):
    """Azurill (DLR 080): 30 HP, 0 Retreat, 0-Energy attack Bouncy-Bounce Charge."""

    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DLR"
        self.number = "080"
        self.id = "DLR-080"
        self.name = "Azurill"
        self.hp = 30
        self.max_hp = 30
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
        self.evolveFrom = []
        self.evolved = []
        self.attacks = [
            Attack({"name": "Bouncy-Bounce Charge", "damage": 0, "cost": [], "text": "Search your deck for an Energy card and attach it to 1 of your Benched Pokemon. Then, shuffle your deck."})
        ]

    def get_actions(self, state):
        if self.position != PokemonPosition.ACTIVE or _is_all_attacks_locked(self, state):
            return []
        return [AttackAction(state.turn, self, self.attacks[0], tgt) for tgt in opponent_active(state)]

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            player = current_player(state)
            energies = [c for c in player.left if isinstance(c, EnergyCard)]
            if energies and player.bench:
                e_spec = choose_card_actions(
                    player.id,
                    player.id,
                    0,
                    1,
                    energies,
                    tips="Bouncy-Bounce Charge: Choose up to 1 Energy card from your deck to attach to a Benched Pokemon.",
                    source=self,
                )
                chosen_e = yield from reduce_choose_card_actions(e_spec, state)
                if chosen_e and chosen_e[0] in player.left:
                    e_card = chosen_e[0]
                    t_spec = choose_card_actions(
                        player.id,
                        player.id,
                        1,
                        1,
                        list(player.bench),
                        indexed=True,
                        tips=f"Bouncy-Bounce Charge: Choose a Benched Pokemon to attach {e_card.name} to.",
                        source=self,
                    )
                    tgt = (yield from reduce_choose_card_actions(t_spec, state))[0]
                    tgt.energy.extend(e_card.provides)
                    ptcg_utils.move_cards(
                        e_card,
                        (player.id, CardPosition.LEFT),
                        (player.id, CardPosition.BENCH_ATTACHMENT, tgt.index),
                        state,
                    )
                    if getattr(e_card, "grass_hp_bonus", 0) > 0 and tgt.cardType == CardType.GRASS:
                        tgt.max_hp = pokemon_max_hp(tgt) + int(e_card.grass_hp_bonus)
                        tgt.hp = int(tgt.hp) + int(e_card.grass_hp_bonus)
            shuffle_cards(player.left, state)
            yield from trigger_powerglass_if_equipped(self, player, state)
            ptcg_utils.next_turn(state)


class WHT084Hilda(SupporterCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "WHT"
        self.number = "084"
        self.id = "WHT-084"
        self.name = "Hilda"
        self.cardType = CardType.NONE
        self.text = "Search your deck for an Evolution Pokemon and an Energy card, reveal them, and put them into your hand. Then, shuffle your deck."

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
        evos = [c for c in player.left if isinstance(c, PokemonCard) and c.stage != Stage.BASIC]
        if evos:
            p_spec = choose_card_actions(
                player.id,
                player.id,
                0,
                1,
                evos,
                tips="Hilda: Choose up to 1 Evolution Pokemon from your deck.",
                source=self,
            )
            chosen = yield from reduce_choose_card_actions(p_spec, state)
            if chosen and chosen[0] in player.left:
                ptcg_utils.move_cards(chosen[0], (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
        energies = [c for c in player.left if isinstance(c, EnergyCard)]
        if energies:
            e_spec = choose_card_actions(
                player.id,
                player.id,
                0,
                1,
                energies,
                tips="Hilda: Choose up to 1 Energy card from your deck.",
                source=self,
            )
            chosen_e = yield from reduce_choose_card_actions(e_spec, state)
            if chosen_e and chosen_e[0] in player.left:
                ptcg_utils.move_cards(chosen_e[0], (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
        shuffle_cards(player.left, state)


class TEF146Eri(SupporterCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TEF"
        self.number = "146"
        self.id = "TEF-146"
        self.name = "Eri"
        self.cardType = CardType.NONE
        self.text = "Your opponent reveals their hand, and you discard up to 2 Item cards you find there."

    def get_actions(self, state):
        player = current_player(state)
        if not player.supporterPlayedTurn and len(opponent_player(state).hand) > 0:
            return [UseSupporterAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseSupporterAction):
            return
        player = current_player(state)
        opp = opponent_player(state)
        player.supporterPlayedTurn = True
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        opp_items = [c for c in opp.hand if isinstance(c, ItemCard)]
        if opp_items:
            p_spec = choose_card_actions(
                player.id,
                opp.id,
                0,
                min(2, len(opp_items)),
                opp_items,
                tips="Eri: Choose up to 2 Item cards from your opponent's hand to discard.",
                source=self,
            )
            chosen = yield from reduce_choose_card_actions(p_spec, state)
            for item in chosen:
                if item in opp.hand:
                    ptcg_utils.move_cards(item, (opp.id, CardPosition.HAND), (opp.id, CardPosition.DISCARD), state)


class SFA064XerosicsMachinations(SupporterCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "SFA"
        self.number = "064"
        self.id = "SFA-064"
        self.name = "Xerosic's Machinations"
        self.cardType = CardType.NONE
        self.text = "Your opponent discards cards from their hand until they have 3 cards in their hand."

    def get_actions(self, state):
        player = current_player(state)
        if not player.supporterPlayedTurn and len(opponent_player(state).hand) > 3:
            return [UseSupporterAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseSupporterAction):
            return
        player = current_player(state)
        opp = opponent_player(state)
        player.supporterPlayedTurn = True
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        excess = len(opp.hand) - 3
        if excess > 0:
            saved_turn = state.turn
            state.turn = opp.id
            try:
                p_spec = choose_card_actions(
                    opp.id,
                    opp.id,
                    excess,
                    excess,
                    list(opp.hand),
                    indexed=True,
                    tips=f"Xerosic's Machinations: Discard {excess} card(s) from your hand until you have 3 left.",
                    source=self,
                )
                chosen = yield from reduce_choose_card_actions(p_spec, state)
                for c in chosen:
                    if c in opp.hand:
                        ptcg_utils.move_cards(c, (opp.id, CardPosition.HAND), (opp.id, CardPosition.DISCARD), state)
            finally:
                state.turn = saved_turn


class PFL091JumboIceCream(ItemCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "PFL"
        self.number = "091"
        self.id = "PFL-091"
        self.name = "Jumbo Ice Cream"
        self.cardType = CardType.NONE
        self.text = "Heal 80 damage from your Active Pokemon that has 3 or more Energy attached."

    def get_actions(self, state):
        player = current_player(state)
        if not player.active:
            return []
        act = player.active[0]
        if len(act.energy) >= 3 and int(act.hp) < pokemon_max_hp(act):
            return [UseItemAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseItemAction):
            return
        player = current_player(state)
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        if player.active:
            act = player.active[0]
            if len(act.energy) >= 3:
                act.hp = min(pokemon_max_hp(act), int(act.hp) + 80)


class DLR101TastyRiceBall(ItemCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DLR"
        self.number = "101"
        self.id = "DLR-101"
        self.name = "Tasty Rice Ball"
        self.cardType = CardType.NONE
        self.text = "Heal 30 damage from your Active Pokemon. For each Tasty Rice Ball card (not including this card) in your discard pile, heal 30 more damage."

    def get_actions(self, state):
        player = current_player(state)
        if player.active and int(player.active[0].hp) < pokemon_max_hp(player.active[0]):
            return [UseItemAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseItemAction):
            return
        player = current_player(state)
        other_balls = sum(1 for c in player.discard if getattr(c, "name", "") == "Tasty Rice Ball")
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        if player.active:
            act = player.active[0]
            heal_amt = 30 + 30 * other_balls
            act.hp = min(pokemon_max_hp(act), int(act.hp) + heal_amt)


class CRI080PrismTower(StadiumCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "CRI"
        self.number = "080"
        self.id = "CRI-080"
        self.name = "Prism Tower"
        self.cardType = CardType.NONE
        self.playedFrom = None
        self.ability = [
            ActiveAbility(
                {
                    "name": "Prism Tower",
                    "abilityType": AbilityType.ACTIVE_ABILITY,
                    "onceUsedPerTurn": True,
                    "text": "Once during each player's turn, that player may discard 2 cards from their hand in order to draw a card.",
                }
            )
        ]
        self.text = "Once during each player's turn, that player may discard 2 cards from their hand in order to draw a card."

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
        if (
            self in state.stadium
            and len(player.hand) >= 2
            and len(player.left) > 0
            and not player.onceUsedTurn.get("Prism Tower", False)
        ):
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
            if len(player.hand) < 2:
                return
            p_spec = choose_card_actions(
                player.id,
                player.id,
                2,
                2,
                list(player.hand),
                indexed=True,
                tips="Prism Tower: Choose 2 cards from your hand to discard, then draw 1 card.",
                source=self,
            )
            chosen = yield from reduce_choose_card_actions(p_spec, state)
            for c in chosen:
                if c in player.hand:
                    ptcg_utils.move_cards(c, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
            if player.left:
                ptcg_utils.move_cards(player.left[0], (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
            player.onceUsedTurn["Prism Tower"] = True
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


class TWM149FestivalGrounds(StadiumCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TWM"
        self.number = "149"
        self.id = "TWM-149"
        self.name = "Festival Grounds"
        self.cardType = CardType.NONE
        self.prevents_status_with_energy = True
        self.playedFrom = None
        self.text = "Each Pokemon that has any Energy attached recovers from all Special Conditions and can't be affected by any Special Conditions."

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
            sync_festival_grounds_status(state)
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


class POR077LumioseCity(StadiumCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "POR"
        self.number = "077"
        self.id = "POR-077"
        self.name = "Lumiose City"
        self.cardType = CardType.NONE
        self.playedFrom = None
        self.ability = [
            ActiveAbility(
                {
                    "name": "Lumiose City",
                    "abilityType": AbilityType.ACTIVE_ABILITY,
                    "onceUsedPerTurn": True,
                    "text": "Once during each player's turn, search your deck for a Basic Pokemon and put it onto your Bench. Shuffle your deck and end your turn.",
                }
            )
        ]
        self.text = "Once during each player's turn, search your deck for a Basic Pokemon to Bench, shuffle, and end your turn."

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
        if (
            self in state.stadium
            and len(player.left) > 0
            and len(player.bench) < int(getattr(player, "benchSize", 5))
            and not player.onceUsedTurn.get("Lumiose City", False)
        ):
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
            basics = [c for c in player.left if isinstance(c, PokemonCard) and c.stage == Stage.BASIC]
            if basics and len(player.bench) < int(getattr(player, "benchSize", 5)):
                p_spec = choose_card_actions(
                    player.id,
                    player.id,
                    0,
                    1,
                    basics,
                    tips="Lumiose City: Choose up to 1 Basic Pokemon to put onto your Bench (ends your turn).",
                    source=self,
                )
                chosen = yield from reduce_choose_card_actions(p_spec, state)
                if chosen and chosen[0] in player.left:
                    mon = chosen[0]
                    mon.position = PokemonPosition.BENCH
                    ptcg_utils.move_cards(mon, (player.id, CardPosition.LEFT), (player.id, CardPosition.BENCH), state)
            shuffle_cards(player.left, state)
            player.onceUsedTurn["Lumiose City"] = True
            ptcg_utils.next_turn(state)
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


class JTG159SpikyEnergy(EnergyCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "JTG"
        self.number = "159"
        self.id = "JTG-159"
        self.name = "Spiky Energy"
        self.cardType = CardType.COLORLESS
        self.energyType = EnergyType.SPECIAL
        self.provides = [CardType.COLORLESS]
        self.spiky_damage_counters = 2
        self.text = "Provides {C}. If the Active Pokemon this is attached to is damaged by an opponent's attack (even if KO'd), put 2 damage counters on the Attacking Pokemon."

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


class POR086GrowingGrassEnergy(EnergyCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "POR"
        self.number = "086"
        self.id = "POR-086"
        self.name = "Growing Grass Energy"
        self.cardType = CardType.GRASS
        self.energyType = EnergyType.SPECIAL
        self.provides = [CardType.GRASS]
        self.grass_hp_bonus = 20
        self.text = "Provides {G}. The Grass Pokemon this card is attached to gets +20 HP."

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
        if getattr(target, "cardType", None) == CardType.GRASS:
            target.max_hp = pokemon_max_hp(target) + 20
            target.hp = int(target.hp) + 20
        player.energyPlayedTurn = True


# =========================================================================
# OGERPON MEGANIUM DECK CARDS
# =========================================================================

class MEG008Chikorita(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "MEG"
        self.number = "008"
        self.id = "MEG-008"
        self.name = "Chikorita"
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
        self.attacks = [Attack({"name": "Razor Leaf", "damage": 20, "cost": [CardType.GRASS], "text": ""})]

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


class MEG009Bayleef(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "MEG"
        self.number = "009"
        self.id = "MEG-009"
        self.name = "Bayleef"
        self.hp = 110
        self.max_hp = 110
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.STAGE_1
        self.cardType = CardType.GRASS
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.FIRE]
        self.resistance = []
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Chikorita"]
        self.evolved = []
        self.attacks = [
            Attack({"name": "Push Down", "damage": 50, "cost": [CardType.GRASS, CardType.COLORLESS], "text": "Switch out your opponent's Active Pokemon to the Bench."})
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
            opponent = opponent_player(state)
            yield from reduce_attack_action(action, state, auto_end_turn=False)
            if opponent.active and opponent.bench:
                sw_spec = choose_card_actions(
                    opponent.id,
                    opponent.id,
                    1,
                    1,
                    list(opponent.bench),
                    indexed=True,
                    tips="Push Down: Choose a Benched Pokemon to become your new Active Pokemon.",
                    source=self,
                )
                picked = (yield from reduce_choose_card_actions(sw_spec, state))[0]
                if picked in opponent.bench and opponent.active:
                    ptcg_utils.switch_pokemon(picked, opponent.active[0], opponent)
            yield from trigger_powerglass_if_equipped(self, player, state)
            ptcg_utils.next_turn(state)


class MEG010Meganium(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "MEG"
        self.number = "010"
        self.id = "MEG-010"
        self.name = "Meganium"
        self.hp = 160
        self.max_hp = 160
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.STAGE_2
        self.cardType = CardType.GRASS
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.FIRE]
        self.resistance = []
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Bayleef"]
        self.evolved = []
        self.doubles_basic_grass = True
        self.ability = [
            PassiveAbility(
                {
                    "name": "Wild Growth",
                    "abilityType": AbilityType.PASSIVE_ABILITY,
                    "abilityTrigger": AbilityTrigger.ATTACKED,
                    "onceUsedPerTurn": False,
                    "text": "Each Basic Grass Energy attached to all of your Pokemon provides {G}{G} Energy. Doesn't stack.",
                }
            )
        ]
        self.attacks = [
            Attack({"name": "Solar Beam", "damage": 140, "cost": [CardType.GRASS, CardType.GRASS, CardType.COLORLESS, CardType.COLORLESS], "text": ""})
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
            sync_meganium_wild_growth(state)
        elif isinstance(action, AttackAction):
            yield from reduce_attack_action(action, state)


class DLR015Smoliv(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DLR"
        self.number = "015"
        self.id = "DLR-015"
        self.name = "Smoliv"
        self.hp = 60
        self.max_hp = 60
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
        self.attacks = [Attack({"name": "Spray Fluid", "damage": 20, "cost": [CardType.GRASS], "text": ""})]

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


class DLR016Dolliv(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DLR"
        self.number = "016"
        self.id = "DLR-016"
        self.name = "Dolliv"
        self.hp = 90
        self.max_hp = 90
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
        self.evolveFrom = ["Smoliv"]
        self.evolved = []
        self.attacks = [Attack({"name": "Leaf Step", "damage": 40, "cost": [CardType.GRASS], "text": ""})]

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


class DRI023ArbolivaEX(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "023"
        self.id = "DRI-023"
        self.name = "Arboliva ex"
        self.hp = 310
        self.max_hp = 310
        self.pokemonType = PokemonType.EX
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.STAGE_2
        self.cardType = CardType.GRASS
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.FIRE]
        self.resistance = []
        self.prize = 2
        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Dolliv"]
        self.evolved = []
        self.attacks = [
            Attack({"name": "Oil Salvo", "damage": 0, "cost": [CardType.GRASS], "text": "Choose 1 of your opponent's Pokemon 6 times (20 damage each, ignoring Weakness and Resistance)."}),
            Attack({"name": "Aroma Shot", "damage": 160, "cost": [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS], "text": "This Pokemon recovers from all Special Conditions."}),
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
            opponent = opponent_player(state)
            if action.attack.name == "Oil Salvo":
                hits: dict[PokemonCard, int] = {}
                opp_mons = list(opponent.active) + list(opponent.bench)
                for step_num in range(1, 7):
                    if not opp_mons:
                        break
                    p_spec = choose_card_actions(
                        player.id,
                        opponent.id,
                        1,
                        1,
                        opp_mons,
                        indexed=True,
                        tips=f"Oil Salvo ({step_num}/6): Choose 1 opponent Pokemon to deal 20 damage to.",
                        source=self,
                    )
                    tgt = (yield from reduce_choose_card_actions(p_spec, state))[0]
                    hits[tgt] = hits.get(tgt, 0) + 20
                for tgt, dmg in hits.items():
                    if getattr(tgt, "immune_to_ex_damage", False):
                        continue
                    if tgt.position == PokemonPosition.BENCH and _is_bench_protected_from_attack_damage(tgt, opponent):
                        continue
                    tgt.hp -= dmg
                for tgt in [m for m in list(opponent.bench) if m.hp <= 0]:
                    if tgt in opponent.bench:
                        yield from _handle_knockout(tgt, player, opponent, state)
                for tgt in [m for m in list(opponent.active) if m.hp <= 0]:
                    if tgt in opponent.active:
                        yield from _handle_knockout(tgt, player, opponent, state)
                yield from trigger_powerglass_if_equipped(self, player, state)
                ptcg_utils.next_turn(state)
            elif action.attack.name == "Aroma Shot":
                if hasattr(self, "specialConditions"):
                    self.specialConditions.clear()
                self._is_poisoned = False
                yield from reduce_attack_action(action, state)
            else:
                yield from reduce_attack_action(action, state)


class PFL087Dawn(SupporterCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "PFL"
        self.number = "087"
        self.id = "PFL-087"
        self.name = "Dawn"
        self.cardType = CardType.NONE
        self.text = "Search your deck for a Basic Pokemon, a Stage 1 Pokemon, and a Stage 2 Pokemon, reveal them, and put them into your hand. Then, shuffle your deck."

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
        for stg, label in ((Stage.BASIC, "Basic"), (Stage.STAGE_1, "Stage 1"), (Stage.STAGE_2, "Stage 2")):
            cands = [c for c in player.left if isinstance(c, PokemonCard) and c.stage == stg]
            if cands:
                p_spec = choose_card_actions(
                    player.id,
                    player.id,
                    0,
                    1,
                    cands,
                    tips=f"Dawn: Choose up to 1 {label} Pokemon from your deck.",
                    source=self,
                )
                chosen = yield from reduce_choose_card_actions(p_spec, state)
                if chosen and chosen[0] in player.left:
                    ptcg_utils.move_cards(chosen[0], (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
        shuffle_cards(player.left, state)


class TWM155LanasAid(SupporterCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TWM"
        self.number = "155"
        self.id = "TWM-155"
        self.name = "Lana's Aid"
        self.cardType = CardType.NONE
        self.text = "Put up to 3 in any combination of Pokemon without a Rule Box and Basic Energy cards from your discard pile into your hand."

    @staticmethod
    def _valid_targets(player) -> list[Card]:
        return [
            c
            for c in player.discard
            if (
                isinstance(c, PokemonCard)
                and c.pokemonType == PokemonType.NORMAL
                and c.pokemonRule == PokemonRule.NONE
            )
            or (c.superType == SuperType.ENERGY and c.energyType == EnergyType.BASIC)
        ]

    def get_actions(self, state):
        player = current_player(state)
        if not player.supporterPlayedTurn and self._valid_targets(player):
            return [UseSupporterAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseSupporterAction):
            return
        player = current_player(state)
        player.supporterPlayedTurn = True
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        cands = self._valid_targets(player)
        if cands:
            p_spec = choose_card_actions(
                player.id,
                player.id,
                1,
                min(3, len(cands)),
                cands,
                indexed=True,
                tips="Lana's Aid: Choose up to 3 non-Rule-Box Pokemon and/or Basic Energy from discard.",
                source=self,
            )
            chosen = yield from reduce_choose_card_actions(p_spec, state)
            for c in chosen:
                if c in player.discard:
                    ptcg_utils.move_cards(c, (player.id, CardPosition.DISCARD), (player.id, CardPosition.HAND), state)


class SCR132Briar(SupporterCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "SCR"
        self.number = "132"
        self.id = "SCR-132"
        self.name = "Briar"
        self.cardType = CardType.NONE
        self.text = "Play only if your opponent has exactly 2 Prize cards remaining. During this turn, if your opponent's Active Pokemon is KO'd by damage from your Tera Pokemon's attack, take 1 more Prize card."

    def get_actions(self, state):
        player = current_player(state)
        opp = opponent_player(state)
        if not player.supporterPlayedTurn and len(opp.prize) == 2:
            return [UseSupporterAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseSupporterAction):
            return
        player = current_player(state)
        player.supporterPlayedTurn = True
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        player.briar_active_turn = state.turn_number


class TWM143BugCatchingSet(ItemCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TWM"
        self.number = "143"
        self.id = "TWM-143"
        self.name = "Bug Catching Set"
        self.cardType = CardType.NONE
        self.text = "Look at the top 7 cards of your deck. Put up to 2 Grass Pokemon and/or Basic Grass Energy cards into your hand. Shuffle the rest back into your deck."

    def get_actions(self, state):
        if len(current_player(state).left) > 0:
            return [UseItemAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseItemAction):
            return
        player = current_player(state)
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        top7 = player.left[: min(7, len(player.left))]
        cands = [
            c
            for c in top7
            if (isinstance(c, PokemonCard) and c.cardType == CardType.GRASS)
            or (c.superType == SuperType.ENERGY and c.energyType == EnergyType.BASIC and c.cardType == CardType.GRASS)
        ]
        if cands:
            p_spec = choose_card_actions(
                player.id,
                player.id,
                0,
                min(2, len(cands)),
                cands,
                tips="Bug Catching Set: Choose up to 2 Grass Pokemon / Basic Grass Energy from top 7 cards.",
                source=self,
            )
            chosen = yield from reduce_choose_card_actions(p_spec, state)
            for c in chosen:
                if c in player.left:
                    ptcg_utils.move_cards(c, (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
        shuffle_cards(player.left, state)


class MEG117ForestOfVitality(StadiumCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "MEG"
        self.number = "117"
        self.id = "MEG-117"
        self.name = "Forest of Vitality"
        self.cardType = CardType.NONE
        self.enables_grass_fast_evolve = True
        self.playedFrom = None
        self.text = "Each player's Grass Pokemon can evolve into Grass Pokemon during the turn they play those Pokemon, except during their first turn."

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
