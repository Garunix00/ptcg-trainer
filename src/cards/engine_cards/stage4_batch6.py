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
    flip_coin,
    opponent_active,
    opponent_player,
    shuffle_cards,
)
from src.cards.engine_cards.stage2_batch3 import pokemon_max_hp
from src.cards.engine_cards.stage4_batch2 import trigger_powerglass_if_equipped
from src.cards.engine_cards.stage4_batch3 import _ModeChoice, has_festival_grounds
from src.cards.engine_cards.stage4_batch4 import is_pokemon_ability_suppressed
from src.cards.engine_cards.stage4_batch5 import _rebuild_mon_energy
from src.cards.engine_cards.stage4_nzoroark import _is_all_attacks_locked


def is_team_rockets_pokemon(card: object) -> bool:
    return isinstance(card, PokemonCard) and str(getattr(card, "name", "")).startswith("Team Rocket's ")


def is_team_rockets_supporter(card: object) -> bool:
    return isinstance(card, SupporterCard) and "team rocket" in str(getattr(card, "name", "")).lower()


def _can_festival_lead_double(mon: PokemonCard, state) -> bool:
    return (
        getattr(mon, "has_festival_lead", False)
        and has_festival_grounds(state)
        and not is_pokemon_ability_suppressed(mon, state)
    )


def _run_festival_lead_attack(mon: PokemonCard, action: AttackAction, state, swing_fn):
    """Execute attack once, then if Festival Lead + Festival Grounds are active, allow a 2nd swing."""
    player = current_player(state)
    opp = opponent_player(state)

    yield from swing_fn(action, state)

    if (
        _can_festival_lead_double(mon, state)
        and mon in player.active
        and opp.active
        and check_energy(list(action.attack.cost), list(mon.energy))
    ):
        choice = _ModeChoice("attack_again", f"Festival Lead: Attack again with {action.attack.name}")
        pick_spec = choose_card_actions(
            player.id,
            player.id,
            0,
            1,
            [choice],
            indexed=False,
            tips=f"Festival Lead: Use {action.attack.name} a second time (or choose 0 to end your turn).",
            source=mon,
        )
        picked = yield from reduce_choose_card_actions(pick_spec, state)
        if picked and mon in player.active and opp.active:
            second_act = AttackAction(
                state.turn,
                mon,
                Attack(
                    {
                        "name": action.attack.name,
                        "damage": action.attack.damage,
                        "cost": list(action.attack.cost),
                        "text": action.attack.text,
                    }
                ),
                opp.active[0],
            )
            yield from swing_fn(second_act, state)

    yield from trigger_powerglass_if_equipped(mon, player, state)
    ptcg_utils.next_turn(state)


class _AttackNameChoice(Card):
    def __init__(self, atk: Attack) -> None:
        super().__init__()
        self.mode_key = f"atk:{atk.name}"
        self.target_attack = atk
        self.id = f"ATK-{atk.name}"
        self.name = f"Torment lock: {atk.name}"

    def get_actions(self, state):
        return []

    def reduce_action(self, action, state):
        return None


# =========================================================================
# TEAM ROCKET'S HONCHKROW DECK CARDS
# =========================================================================

class DRI127TeamRocketsMurkrow(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "127"
        self.id = "DRI-127"
        self.name = "Team Rocket's Murkrow"
        self.hp = 80
        self.max_hp = 80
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
            Attack({"name": "Deceit", "damage": 0, "cost": [CardType.COLORLESS], "text": "Search your deck for a Supporter card and put it into your hand. Then, shuffle your deck."}),
            Attack({"name": "Torment", "damage": 30, "cost": [CardType.DARK, CardType.COLORLESS], "text": "Choose 1 of your opponent's Active Pokemon's attacks. During your opponent's next turn, that Pokemon can't use that attack."}),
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
            opp = opponent_player(state)
            if action.attack.name == "Deceit":
                supps = [c for c in player.left if isinstance(c, SupporterCard)]
                if supps:
                    p_spec = choose_card_actions(
                        player.id,
                        player.id,
                        0,
                        1,
                        supps,
                        tips="Deceit: Choose up to 1 Supporter card from your deck.",
                        source=self,
                    )
                    chosen = yield from reduce_choose_card_actions(p_spec, state)
                    if chosen and chosen[0] in player.left:
                        ptcg_utils.move_cards(chosen[0], (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
                shuffle_cards(player.left, state)
                yield from trigger_powerglass_if_equipped(self, player, state)
                ptcg_utils.next_turn(state)
            elif action.attack.name == "Torment":
                target = action.target
                yield from reduce_attack_action(action, state, auto_end_turn=False)
                locked_atk_name = None
                if target in opp.active and getattr(target, "attacks", None):
                    choices = [_AttackNameChoice(a) for a in target.attacks]
                    if len(choices) == 1:
                        locked_atk_name = choices[0].target_attack.name
                    else:
                        a_spec = choose_card_actions(
                            player.id,
                            opp.id,
                            1,
                            1,
                            choices,
                            indexed=False,
                            tips=f"Torment: Choose 1 of {target.name}'s attacks to disable next turn.",
                            source=self,
                        )
                        locked_atk_name = (yield from reduce_choose_card_actions(a_spec, state))[0].target_attack.name
                yield from trigger_powerglass_if_equipped(self, player, state)
                ptcg_utils.next_turn(state)
                if locked_atk_name and target in opp.active:
                    target._locked_attack_name = locked_atk_name
                    target._locked_attack_turn = state.turn_number
            else:
                yield from reduce_attack_action(action, state)


class ASC127TeamRocketsHonchkrow(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "ASC"
        self.number = "127"
        self.id = "ASC-127"
        self.name = "Team Rocket's Honchkrow"
        self.hp = 130
        self.max_hp = 130
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.STAGE_1
        self.cardType = CardType.DARK
        self.retreat = [CardType.COLORLESS]
        self.weakness = [CardType.LIGHTNING]
        self.resistance = [CardType.FIGHTING]
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Team Rocket's Murkrow"]
        self.evolved = []
        self.attacks = [
            Attack({"name": "Rocket Feathers", "damage": 60, "cost": [CardType.COLORLESS, CardType.COLORLESS], "text": "Discard any number of Team Rocket Supporters from your hand; 60 damage for each card discarded."}),
            Attack({"name": "Hammer In", "damage": 100, "cost": [CardType.DARK, CardType.COLORLESS, CardType.COLORLESS], "text": ""}),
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
            if action.attack.name == "Rocket Feathers":
                player = current_player(state)
                tr_supps = [c for c in player.hand if is_team_rockets_supporter(c)]
                discarded = 0
                if tr_supps:
                    p_spec = choose_card_actions(
                        player.id,
                        player.id,
                        0,
                        len(tr_supps),
                        tr_supps,
                        indexed=True,
                        tips="Rocket Feathers: Discard any number of Team Rocket Supporters (60 damage each).",
                        source=self,
                    )
                    chosen = yield from reduce_choose_card_actions(p_spec, state)
                    for c in chosen:
                        if c in player.hand:
                            ptcg_utils.move_cards(c, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
                            discarded += 1
                dyn = Attack({"name": "Rocket Feathers", "damage": 60 * discarded, "cost": list(action.attack.cost), "text": action.attack.text})
                yield from reduce_attack_action(AttackAction(state.turn, self, dyn, action.target), state)
            else:
                yield from reduce_attack_action(action, state)


class DRI153TeamRocketsPorygon(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "153"
        self.id = "DRI-153"
        self.name = "Team Rocket's Porygon"
        self.hp = 60
        self.max_hp = 60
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
            Attack({"name": "Hacking", "damage": 0, "cost": [CardType.COLORLESS], "text": "Discard a card from your hand. If you do, your opponent discards a card from their hand."})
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
            opp = opponent_player(state)
            if player.hand:
                p_spec = choose_card_actions(
                    player.id,
                    player.id,
                    1,
                    1,
                    list(player.hand),
                    indexed=True,
                    tips="Hacking: Choose 1 card from your hand to discard.",
                    source=self,
                )
                chosen = yield from reduce_choose_card_actions(p_spec, state)
                if chosen and chosen[0] in player.hand:
                    ptcg_utils.move_cards(chosen[0], (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
                    if opp.hand:
                        saved_turn = state.turn
                        state.turn = opp.id
                        try:
                            o_spec = choose_card_actions(
                                opp.id,
                                opp.id,
                                1,
                                1,
                                list(opp.hand),
                                indexed=True,
                                tips="Hacking: Choose 1 card from your hand to discard.",
                                source=self,
                            )
                            o_chosen = yield from reduce_choose_card_actions(o_spec, state)
                            if o_chosen and o_chosen[0] in opp.hand:
                                ptcg_utils.move_cards(o_chosen[0], (opp.id, CardPosition.HAND), (opp.id, CardPosition.DISCARD), state)
                        finally:
                            state.turn = saved_turn
            yield from trigger_powerglass_if_equipped(self, player, state)
            ptcg_utils.next_turn(state)


class DRI154TeamRocketsPorygon2(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "154"
        self.id = "DRI-154"
        self.name = "Team Rocket's Porygon2"
        self.hp = 90
        self.max_hp = 90
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.STAGE_1
        self.cardType = CardType.COLORLESS
        self.retreat = [CardType.COLORLESS]
        self.weakness = [CardType.FIGHTING]
        self.resistance = []
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Team Rocket's Porygon"]
        self.evolved = []
        self.attacks = [
            Attack({"name": "R Command", "damage": 20, "cost": [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS], "text": "20 damage for each Team Rocket Supporter in your discard pile."})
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
            cnt = sum(1 for c in player.discard if is_team_rockets_supporter(c))
            dyn = Attack({"name": "R Command", "damage": 20 * cnt, "cost": list(action.attack.cost), "text": action.attack.text})
            yield from reduce_attack_action(AttackAction(state.turn, self, dyn, action.target), state)


class DRI051TeamRocketsArticuno(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "051"
        self.id = "DRI-051"
        self.name = "Team Rocket's Articuno"
        self.hp = 120
        self.max_hp = 120
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.WATER
        self.retreat = [CardType.COLORLESS]
        self.weakness = [CardType.LIGHTNING]
        self.resistance = [CardType.FIGHTING]
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.has_repelling_veil = True
        self.ability = [
            PassiveAbility(
                {
                    "name": "Repelling Veil",
                    "abilityType": AbilityType.PASSIVE_ABILITY,
                    "abilityTrigger": AbilityTrigger.ATTACKED,
                    "onceUsedPerTurn": False,
                    "text": "Prevent all effects of attacks used by your opponent's Pokemon done to your Basic Team Rocket's Pokemon.",
                }
            )
        ]
        self.attacks = [
            Attack({"name": "Dark Frost", "damage": 60, "cost": [CardType.WATER, CardType.COLORLESS, CardType.COLORLESS], "text": "If this Pokemon has any Team Rocket's Energy attached, this attack does 60 more damage."})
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
            has_tr_e = any(getattr(a, "is_team_rockets_energy", False) for a in self.attachment)
            dyn = Attack({"name": "Dark Frost", "damage": 120 if has_tr_e else 60, "cost": list(action.attack.cost), "text": action.attack.text})
            yield from reduce_attack_action(AttackAction(state.turn, self, dyn, action.target), state)


class DRI170TeamRocketsArcher(SupporterCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "170"
        self.id = "DRI-170"
        self.name = "Team Rocket's Archer"
        self.cardType = CardType.NONE
        self.text = "Use only if any of your Team Rocket's Pokemon were KO'd during opponent's last turn. Each player shuffles hand into deck; you draw 5, opponent draws 3."

    def get_actions(self, state):
        player = current_player(state)
        if not player.supporterPlayedTurn and getattr(player, "team_rocket_ko_last_turn", False):
            return [UseSupporterAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseSupporterAction):
            return
        player = current_player(state)
        opp = opponent_player(state)
        player.supporterPlayedTurn = True
        player.team_rocket_supporter_played = True
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)

        for pl, draw_cnt in ((player, 5), (opp, 3)):
            if pl.hand:
                ptcg_utils.move_cards(list(pl.hand), (pl.id, CardPosition.HAND), (pl.id, CardPosition.LEFT), state)
            shuffle_cards(pl.left, state)
            n = min(draw_cnt, len(pl.left))
            if n > 0:
                ptcg_utils.move_cards(pl.left[:n], (pl.id, CardPosition.LEFT), (pl.id, CardPosition.HAND), state)


class DRI171TeamRocketsAriana(SupporterCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "171"
        self.id = "DRI-171"
        self.name = "Team Rocket's Ariana"
        self.cardType = CardType.NONE
        self.text = "Draw until you have 5 cards in hand (or 8 if all of your Pokemon in play are Team Rocket's Pokemon)."

    @staticmethod
    def _target_hand_size(state) -> int:
        mons = current_all_pokemon(state)
        return 8 if (mons and all(is_team_rockets_pokemon(m) for m in mons)) else 5

    def get_actions(self, state):
        player = current_player(state)
        if player.supporterPlayedTurn or len(player.left) == 0:
            return []
        if (len(player.hand) - 1) < self._target_hand_size(state):
            return [UseSupporterAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseSupporterAction):
            return
        player = current_player(state)
        player.supporterPlayedTurn = True
        player.team_rocket_supporter_played = True
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        target = self._target_hand_size(state)
        need = max(0, target - len(player.hand))
        draw_n = min(need, len(player.left))
        if draw_n > 0:
            ptcg_utils.move_cards(player.left[:draw_n], (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)


class DRI177TeamRocketsProton(SupporterCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "177"
        self.id = "DRI-177"
        self.name = "Team Rocket's Proton"
        self.cardType = CardType.NONE
        self.text = "If you go first, you may use this card during your first turn. Search your deck for up to 3 Basic Team Rocket's Pokemon and put them into your hand."

    def get_actions(self, state):
        player = current_player(state)
        if len(player.left) == 0:
            return []
        can_t0 = player.firstTurn and getattr(state, "turn_number", 0) == 0 and not getattr(player, "_proton_used_t0", False)
        if (not player.supporterPlayedTurn) or can_t0:
            return [UseSupporterAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseSupporterAction):
            return
        player = current_player(state)
        player.supporterPlayedTurn = True
        player._proton_used_t0 = True
        player.team_rocket_supporter_played = True
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        cands = [c for c in player.left if is_team_rockets_pokemon(c) and c.stage == Stage.BASIC]
        if cands:
            p_spec = choose_card_actions(
                player.id,
                player.id,
                0,
                min(3, len(cands)),
                cands,
                tips="Team Rocket's Proton: Choose up to 3 Basic Team Rocket's Pokemon.",
                source=self,
            )
            chosen = yield from reduce_choose_card_actions(p_spec, state)
            for c in chosen:
                if c in player.left:
                    ptcg_utils.move_cards(c, (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
        shuffle_cards(player.left, state)


class DRI174TeamRocketsGiovanni(SupporterCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "174"
        self.id = "DRI-174"
        self.name = "Team Rocket's Giovanni"
        self.cardType = CardType.NONE
        self.text = "Switch your Active Team Rocket's Pokemon with 1 of your Benched Team Rocket's Pokemon. If you do, switch in 1 of your opponent's Benched Pokemon to the Active Spot."

    def get_actions(self, state):
        player = current_player(state)
        if player.supporterPlayedTurn or not player.active:
            return []
        if is_team_rockets_pokemon(player.active[0]) and any(is_team_rockets_pokemon(m) for m in player.bench):
            return [UseSupporterAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseSupporterAction):
            return
        player = current_player(state)
        opp = opponent_player(state)
        player.supporterPlayedTurn = True
        player.team_rocket_supporter_played = True
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        tr_bench = [m for m in player.bench if is_team_rockets_pokemon(m)]
        if not player.active or not is_team_rockets_pokemon(player.active[0]) or not tr_bench:
            return
        p_spec = choose_card_actions(
            player.id,
            player.id,
            1,
            1,
            tr_bench,
            indexed=True,
            tips="Team Rocket's Giovanni: Choose 1 Benched Team Rocket's Pokemon to switch to Active.",
            source=self,
        )
        picked = (yield from reduce_choose_card_actions(p_spec, state))[0]
        if picked in player.bench and player.active:
            ptcg_utils.switch_pokemon(picked, player.active[0], player)
            if opp.bench and opp.active:
                o_spec = choose_card_actions(
                    player.id,
                    opp.id,
                    1,
                    1,
                    list(opp.bench),
                    indexed=True,
                    tips="Team Rocket's Giovanni: Choose 1 opponent Benched Pokemon to switch to Active.",
                    source=self,
                )
                o_tgt = (yield from reduce_choose_card_actions(o_spec, state))[0]
                if o_tgt in opp.bench and opp.active:
                    ptcg_utils.switch_pokemon(o_tgt, opp.active[0], opp)


class PRE127RotoStick(ItemCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "PRE"
        self.number = "127"
        self.id = "PRE-127"
        self.name = "Roto-Stick"
        self.cardType = CardType.NONE
        self.text = "Look at the top 4 cards of your deck. Reveal any number of Supporter cards you find there and put them into your hand. Shuffle the other cards back into your deck."

    def get_actions(self, state):
        if len(current_player(state).left) > 0:
            return [UseItemAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseItemAction):
            return
        player = current_player(state)
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        top4 = player.left[: min(4, len(player.left))]
        supps = [c for c in top4 if isinstance(c, SupporterCard)]
        if supps:
            p_spec = choose_card_actions(
                player.id,
                player.id,
                0,
                len(supps),
                supps,
                indexed=True,
                tips="Roto-Stick: Choose any number of Supporters from the top 4 cards.",
                source=self,
            )
            chosen = yield from reduce_choose_card_actions(p_spec, state)
            for c in chosen:
                if c in player.left:
                    ptcg_utils.move_cards(c, (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
        shuffle_cards(player.left, state)


class SSP183MiracleHeadset(ItemCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "SSP"
        self.number = "183"
        self.id = "SSP-183"
        self.name = "Miracle Headset"
        self.cardType = CardType.NONE
        self.cardTag = CardTag.ACE_SPEC
        self.is_ace_spec = True
        self.text = "Put up to 2 Supporter cards from your discard pile into your hand."

    def get_actions(self, state):
        if any(isinstance(c, SupporterCard) for c in current_player(state).discard):
            return [UseItemAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseItemAction):
            return
        player = current_player(state)
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        supps = [c for c in player.discard if isinstance(c, SupporterCard)]
        if supps:
            p_spec = choose_card_actions(
                player.id,
                player.id,
                1,
                min(2, len(supps)),
                supps,
                indexed=True,
                tips="Miracle Headset: Choose up to 2 Supporter cards from discard to put into your hand.",
                source=self,
            )
            chosen = yield from reduce_choose_card_actions(p_spec, state)
            for c in chosen:
                if c in player.discard:
                    ptcg_utils.move_cards(c, (player.id, CardPosition.DISCARD), (player.id, CardPosition.HAND), state)


class WHT080BraveBangle(ToolCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "WHT"
        self.number = "080"
        self.id = "WHT-080"
        self.name = "Brave Bangle"
        self.cardType = CardType.NONE
        self.brave_bangle_bonus = 30
        self.hasAttached = False
        self.attachedTo = None
        self.text = "If attached to a Pokemon without a Rule Box, its attacks do 30 more damage to opponent's Active Pokemon ex (before W/R)."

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


class DRI173TeamRocketsFactory(StadiumCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "173"
        self.id = "DRI-173"
        self.name = "Team Rocket's Factory"
        self.cardType = CardType.NONE
        self.playedFrom = None
        self.ability = [
            ActiveAbility(
                {
                    "name": "Team Rocket's Factory",
                    "abilityType": AbilityType.ACTIVE_ABILITY,
                    "onceUsedPerTurn": True,
                    "text": "Once during your turn, if you played a Team Rocket Supporter from hand this turn, draw 2 cards.",
                }
            )
        ]
        self.text = "Once during each player's turn, if they played a Team Rocket Supporter from hand this turn, draw 2 cards."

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
            and getattr(player, "team_rocket_supporter_played", False)
            and len(player.left) > 0
            and not player.onceUsedTurn.get("Team Rocket's Factory", False)
        ):
            return [UseAbilityAction(state.turn, self, self.ability[0])]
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
        elif isinstance(action, UseAbilityAction):
            draw_n = min(2, len(player.left))
            if draw_n > 0:
                ptcg_utils.move_cards(player.left[:draw_n], (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
            player.onceUsedTurn["Team Rocket's Factory"] = True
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


class DRI182TeamRocketsEnergy(EnergyCard):
    """Special Energy (DRI 182): Team Rocket's Pokemon only; provides 2 of {P}/{D}."""

    def __init__(self) -> None:
        super().__init__()
        self.set_name = "DRI"
        self.number = "182"
        self.id = "DRI-182"
        self.name = "Team Rocket's Energy"
        self.cardType = CardType.DARK
        self.energyType = EnergyType.SPECIAL
        self.is_team_rockets_energy = True
        self.provides = [CardType.DARK, CardType.DARK]
        self.text = "Attach only to a Team Rocket's Pokemon. Provides 2 in any combination of {P} and {D} Energy."

    def get_actions(self, state):
        player = current_player(state)
        if player.energyPlayedTurn or self not in player.hand:
            return []
        return [
            AttachEnergyAction(state.turn, self, mon)
            for mon in current_all_pokemon(state)
            if is_team_rockets_pokemon(mon)
        ]

    def reduce_action(self, action, state):
        if not isinstance(action, AttachEnergyAction):
            return
        player = current_player(state)
        target = action.target
        self.provides = (
            [CardType.PSYCHIC, CardType.PSYCHIC]
            if getattr(target, "cardType", None) == CardType.PSYCHIC
            else [CardType.DARK, CardType.DARK]
        )
        target_pos = CardPosition.ACTIVE_ATTACHMENT if target.cardPosition == CardPosition.ACTIVE else CardPosition.BENCH_ATTACHMENT
        target.energy.extend(self.provides)
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, target_pos, target.index), state)
        player.energyPlayedTurn = True


# =========================================================================
# FESTIVAL LEAD DECK CARDS
# =========================================================================

class TWM017Applin(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TWM"
        self.number = "017"
        self.id = "TWM-017"
        self.name = "Applin"
        self.hp = 40
        self.max_hp = 40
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
            Attack({"name": "Tumbling Attack", "damage": 10, "cost": [CardType.GRASS], "text": "Flip a coin. If heads, this attack does 20 more damage."})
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
            dmg = 30 if flip_coin(state) == Coin.HEAD else 10
            dyn = Attack({"name": "Tumbling Attack", "damage": dmg, "cost": list(action.attack.cost), "text": action.attack.text})
            yield from reduce_attack_action(AttackAction(state.turn, self, dyn, action.target), state)


class TWM126Applin(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TWM"
        self.number = "126"
        self.id = "TWM-126"
        self.name = "Applin"
        self.hp = 40
        self.max_hp = 40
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
        self.attacks = [
            Attack({"name": "Find a Friend", "damage": 0, "cost": [CardType.COLORLESS], "text": "Search your deck for a Pokemon and put it into your hand. Then, shuffle your deck."}),
            Attack({"name": "Rolling Tackle", "damage": 30, "cost": [CardType.GRASS, CardType.FIRE], "text": ""}),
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
            if action.attack.name == "Find a Friend":
                player = current_player(state)
                mons = [c for c in player.left if isinstance(c, PokemonCard)]
                if mons:
                    p_spec = choose_card_actions(
                        player.id,
                        player.id,
                        0,
                        1,
                        mons,
                        tips="Find a Friend: Choose up to 1 Pokemon from your deck.",
                        source=self,
                    )
                    chosen = yield from reduce_choose_card_actions(p_spec, state)
                    if chosen and chosen[0] in player.left:
                        ptcg_utils.move_cards(chosen[0], (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
                shuffle_cards(player.left, state)
                yield from trigger_powerglass_if_equipped(self, player, state)
                ptcg_utils.next_turn(state)
            else:
                yield from reduce_attack_action(action, state)


class TWM018Dipplin(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TWM"
        self.number = "018"
        self.id = "TWM-018"
        self.name = "Dipplin"
        self.hp = 80
        self.max_hp = 80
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
        self.evolveFrom = ["Applin"]
        self.evolved = []
        self.has_festival_lead = True
        self.ability = [
            PassiveAbility(
                {
                    "name": "Festival Lead",
                    "abilityType": AbilityType.PASSIVE_ABILITY,
                    "abilityTrigger": AbilityTrigger.OTHER,
                    "onceUsedPerTurn": False,
                    "text": "If Festival Grounds is in play, this Pokemon may use an attack it has twice.",
                }
            )
        ]
        self.attacks = [
            Attack({"name": "Do the Wave", "damage": 20, "cost": [CardType.GRASS], "text": "20 damage for each of your Benched Pokemon."})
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

    def _swing_once(self, action: AttackAction, state):
        player = current_player(state)
        dmg = 20 * len(player.bench)
        dyn = Attack({"name": "Do the Wave", "damage": dmg, "cost": list(action.attack.cost), "text": action.attack.text})
        yield from reduce_attack_action(AttackAction(state.turn, self, dyn, action.target), state, auto_end_turn=False)

    def reduce_action(self, action, state):
        if isinstance(action, EvolvePokemonAction):
            ptcg_reducer.reduce_evolve_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            yield from _run_festival_lead_attack(self, action, state, self._swing_once)


class TWM014Grookey(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TWM"
        self.number = "014"
        self.id = "TWM-014"
        self.name = "Grookey"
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
        self.attacks = [
            Attack({"name": "Smash Kick", "damage": 10, "cost": [CardType.GRASS], "text": ""}),
            Attack({"name": "Branch Poke", "damage": 30, "cost": [CardType.GRASS, CardType.GRASS], "text": ""}),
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
            yield from reduce_attack_action(action, state)


class TWM015Thwackey(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TWM"
        self.number = "015"
        self.id = "TWM-015"
        self.name = "Thwackey"
        self.hp = 100
        self.max_hp = 100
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
        self.evolveFrom = ["Grookey"]
        self.evolved = []
        self.abilityUsed = False
        self.ability = [
            ActiveAbility(
                {
                    "name": "Boom Boom Groove",
                    "abilityType": AbilityType.ACTIVE_ABILITY,
                    "onceUsedPerTurn": True,
                    "text": "Once during your turn, if your Active Pokemon has the Festival Lead Ability, search your deck for a card and put it into your hand.",
                }
            )
        ]
        self.attacks = [Attack({"name": "Beat", "damage": 50, "cost": [CardType.GRASS, CardType.GRASS], "text": ""})]

    def get_actions(self, state):
        actions = []
        player = current_player(state)
        if self.position == PokemonPosition.ACTIVE and not _is_all_attacks_locked(self, state):
            for atk in self.attacks:
                if check_energy(list(atk.cost), list(self.energy)):
                    for tgt in opponent_active(state):
                        actions.append(AttackAction(state.turn, self, atk, tgt))
        active_has_fl = bool(
            player.active
            and getattr(player.active[0], "has_festival_lead", False)
            and not is_pokemon_ability_suppressed(player.active[0], state)
        )
        if not self.abilityUsed and active_has_fl and len(player.left) > 0:
            actions.append(UseAbilityAction(state.turn, self, self.ability[0]))
        return actions

    def reduce_action(self, action, state):
        if isinstance(action, EvolvePokemonAction):
            ptcg_reducer.reduce_evolve_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            yield from reduce_attack_action(action, state)
        elif isinstance(action, UseAbilityAction):
            player = current_player(state)
            if player.left:
                p_spec = choose_card_actions(
                    player.id,
                    player.id,
                    0,
                    1,
                    list(player.left),
                    tips="Boom Boom Groove: Search your deck for 1 card to put into your hand.",
                    source=self,
                )
                chosen = yield from reduce_choose_card_actions(p_spec, state)
                if chosen and chosen[0] in player.left:
                    ptcg_utils.move_cards(chosen[0], (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
                shuffle_cards(player.left, state)
            self.abilityUsed = True


class TWM044Goldeen(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TWM"
        self.number = "044"
        self.id = "TWM-044"
        self.name = "Goldeen"
        self.hp = 50
        self.max_hp = 50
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
        self.has_festival_lead = True
        self.ability = [
            PassiveAbility(
                {
                    "name": "Festival Lead",
                    "abilityType": AbilityType.PASSIVE_ABILITY,
                    "abilityTrigger": AbilityTrigger.OTHER,
                    "onceUsedPerTurn": False,
                    "text": "If Festival Grounds is in play, this Pokemon may use an attack it has twice.",
                }
            )
        ]
        self.attacks = [
            Attack({"name": "Whirlpool", "damage": 10, "cost": [CardType.COLORLESS, CardType.COLORLESS], "text": "Flip a coin. If heads, discard an Energy from your opponent's Active Pokemon."})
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

    def _swing_once(self, action: AttackAction, state):
        player = current_player(state)
        opp = opponent_player(state)
        target = action.target
        yield from reduce_attack_action(action, state, auto_end_turn=False)
        if target in opp.active and flip_coin(state) == Coin.HEAD:
            es = [a for a in list(target.attachment) if isinstance(a, EnergyCard)]
            if es:
                e_spec = choose_card_actions(
                    player.id,
                    opp.id,
                    1,
                    1,
                    es,
                    indexed=True,
                    tips="Whirlpool: Heads! Choose 1 Energy on opponent's Active Pokemon to discard.",
                    source=self,
                )
                e_card = (yield from reduce_choose_card_actions(e_spec, state))[0]
                if e_card in target.attachment:
                    ptcg_utils.move_cards(
                        e_card,
                        (opp.id, CardPosition.ACTIVE_ATTACHMENT, target.index),
                        (opp.id, CardPosition.DISCARD),
                        state,
                    )
                    _rebuild_mon_energy(target)

    def reduce_action(self, action, state):
        if isinstance(action, PlayPokemonAction):
            ptcg_reducer.reduce_play_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            yield from _run_festival_lead_attack(self, action, state, self._swing_once)


class PRE021Seaking(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "PRE"
        self.number = "021"
        self.id = "PRE-021"
        self.name = "Seaking"
        self.hp = 110
        self.max_hp = 110
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.STAGE_1
        self.cardType = CardType.WATER
        self.retreat = [CardType.COLORLESS]
        self.weakness = [CardType.LIGHTNING]
        self.resistance = []
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Goldeen"]
        self.evolved = []
        self.has_festival_lead = True
        self.ability = [
            PassiveAbility(
                {
                    "name": "Festival Lead",
                    "abilityType": AbilityType.PASSIVE_ABILITY,
                    "abilityTrigger": AbilityTrigger.OTHER,
                    "onceUsedPerTurn": False,
                    "text": "If Festival Grounds is in play, this Pokemon may use an attack it has twice.",
                }
            )
        ]
        self.attacks = [Attack({"name": "Rapid Draw", "damage": 60, "cost": [CardType.COLORLESS], "text": "Draw 2 cards."})]

    def get_actions(self, state):
        if self.position != PokemonPosition.ACTIVE or _is_all_attacks_locked(self, state):
            return []
        return [
            AttackAction(state.turn, self, atk, tgt)
            for atk in self.attacks
            if check_energy(list(atk.cost), list(self.energy))
            for tgt in opponent_active(state)
        ]

    def _swing_once(self, action: AttackAction, state):
        player = current_player(state)
        yield from reduce_attack_action(action, state, auto_end_turn=False)
        draw_n = min(2, len(player.left))
        if draw_n > 0:
            ptcg_utils.move_cards(player.left[:draw_n], (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)

    def reduce_action(self, action, state):
        if isinstance(action, EvolvePokemonAction):
            ptcg_reducer.reduce_evolve_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            yield from _run_festival_lead_attack(self, action, state, self._swing_once)


class TEF023Rellor(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TEF"
        self.number = "023"
        self.id = "TEF-023"
        self.name = "Rellor"
        self.hp = 50
        self.max_hp = 50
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
        self.attacks = [Attack({"name": "Slight Intrusion", "damage": 30, "cost": [CardType.COLORLESS], "text": "This Pokemon also does 10 damage to itself."})]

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
                yield from reduce_recoil_damage(self, 10, state)
            yield from trigger_powerglass_if_equipped(self, player, state)
            ptcg_utils.next_turn(state)


class TEF024Rabsca(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TEF"
        self.number = "024"
        self.id = "TEF-024"
        self.name = "Rabsca"
        self.hp = 70
        self.max_hp = 70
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
        self.evolveFrom = ["Rellor"]
        self.evolved = []
        self.has_spherical_shield = True
        self.ability = [
            PassiveAbility(
                {
                    "name": "Spherical Shield",
                    "abilityType": AbilityType.PASSIVE_ABILITY,
                    "abilityTrigger": AbilityTrigger.ATTACKED,
                    "onceUsedPerTurn": False,
                    "text": "Prevent all damage from and effects of attacks from your opponent's Pokemon done to your Benched Pokemon.",
                }
            )
        ]
        self.attacks = [Attack({"name": "Psychic", "damage": 10, "cost": [CardType.GRASS], "text": "30 more damage for each Energy attached to opponent's Active Pokemon."})]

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
            dmg = 10 + 30 * len(getattr(action.target, "energy", []))
            dyn = Attack({"name": "Psychic", "damage": dmg, "cost": list(action.attack.cost), "text": action.attack.text})
            yield from reduce_attack_action(AttackAction(state.turn, self, dyn, action.target), state)


class PBL077GladionsFinalBattle(SupporterCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "PBL"
        self.number = "077"
        self.id = "PBL-077"
        self.name = "Gladion's Final Battle"
        self.cardType = CardType.NONE
        self.text = "Use only when it is the last card in your hand. During this turn, attacks by your non-Rule-Box Pokemon do +80 damage to opponent's Active Pokemon."

    def get_actions(self, state):
        player = current_player(state)
        if not player.supporterPlayedTurn and len(player.hand) == 1 and self in player.hand:
            return [UseSupporterAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseSupporterAction):
            return
        player = current_player(state)
        player.supporterPlayedTurn = True
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        player.non_rulebox_damage_bonus = int(getattr(player, "non_rulebox_damage_bonus", 0)) + 80


class TWM154Kieran(SupporterCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "TWM"
        self.number = "154"
        self.id = "TWM-154"
        self.name = "Kieran"
        self.cardType = CardType.NONE
        self.text = "Choose 1: Switch your Active Pokemon with 1 of your Benched Pokemon; or +30 damage to opponent's Active Pokemon ex this turn."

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

        if player.bench and player.active:
            m_spec = choose_card_actions(
                player.id,
                player.id,
                1,
                1,
                [
                    _ModeChoice("damage", "Kieran: +30 damage to opponent's Active Pokemon ex"),
                    _ModeChoice("switch", "Kieran: Switch your Active Pokemon with a Benched Pokemon"),
                ],
                indexed=False,
                tips="Kieran: Choose +30 vs Active ex or Switch Active.",
                source=self,
            )
            mode = (yield from reduce_choose_card_actions(m_spec, state))[0].mode_key
        else:
            mode = "damage"

        if mode == "switch" and player.bench and player.active:
            b_spec = choose_card_actions(
                player.id,
                player.id,
                1,
                1,
                list(player.bench),
                indexed=True,
                tips="Kieran: Choose a Benched Pokemon to switch to Active.",
                source=self,
            )
            picked = (yield from reduce_choose_card_actions(b_spec, state))[0]
            if picked in player.bench and player.active:
                ptcg_utils.switch_pokemon(picked, player.active[0], player)
        else:
            player.ex_damage_bonus = int(getattr(player, "ex_damage_bonus", 0)) + 30


class ASC212ToolScrapper(ItemCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "ASC"
        self.number = "212"
        self.id = "ASC-212"
        self.name = "Tool Scrapper"
        self.cardType = CardType.NONE
        self.text = "Choose up to 2 Pokemon Tools attached to Pokemon (yours or your opponent's) and discard them."

    @staticmethod
    def _all_tools(state) -> list[tuple[ToolCard, PokemonCard, object]]:
        out: list[tuple[ToolCard, PokemonCard, object]] = []
        for pl in (state.player1, state.player2):
            for mon in list(pl.active) + list(pl.bench):
                for att in list(mon.attachment):
                    if isinstance(att, ToolCard):
                        out.append((att, mon, pl))
        return out

    def get_actions(self, state):
        if self._all_tools(state):
            return [UseItemAction(state.turn, self)]
        return []

    def reduce_action(self, action, state):
        if not isinstance(action, UseItemAction):
            return
        player = current_player(state)
        opp = opponent_player(state)
        ptcg_utils.move_cards(self, (player.id, CardPosition.HAND), (player.id, CardPosition.DISCARD), state)
        entries = self._all_tools(state)
        if not entries:
            return
        tools = [t for t, _, _ in entries]
        p_spec = choose_card_actions(
            player.id,
            player.id,
            1,
            min(2, len(tools)),
            tools,
            indexed=True,
            tips="Tool Scrapper: Choose up to 2 attached Pokemon Tools to discard.",
            source=self,
        )
        chosen = yield from reduce_choose_card_actions(p_spec, state)
        for tool in chosen:
            for t, mon, owner in entries:
                if t is tool and t in mon.attachment:
                    src_pos = CardPosition.ACTIVE_ATTACHMENT if mon.cardPosition == CardPosition.ACTIVE else CardPosition.BENCH_ATTACHMENT
                    hp_loss = int(getattr(t, "hp_bonus", 0))
                    if str(getattr(mon, "name", "")).startswith("Cynthia's "):
                        hp_loss += int(getattr(t, "cynthia_hp_bonus", 0))
                    ptcg_utils.move_cards(t, (owner.id, src_pos, mon.index), (owner.id, CardPosition.DISCARD), state)
                    t.hasAttached = False
                    t.attachedTo = None
                    if hp_loss > 0:
                        dmg_on = max(0, pokemon_max_hp(mon) - int(mon.hp))
                        mon.max_hp = max(10, pokemon_max_hp(mon) - hp_loss)
                        mon.hp = mon.max_hp - dmg_on
                        if mon.hp <= 0:
                            attacker = player if owner is opp else opp
                            saved_turn = state.turn
                            state.turn = attacker.id
                            try:
                                yield from _handle_knockout(mon, attacker, owner, state)
                            finally:
                                state.turn = saved_turn
                    break


# =========================================================================
# MEGA SHARPEDO EX DECK CARDS
# =========================================================================

class PFL060Carvanha(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "PFL"
        self.number = "060"
        self.id = "PFL-060"
        self.name = "Carvanha"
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
        self.attacks = [Attack({"name": "Reckless Charge", "damage": 30, "cost": [CardType.DARK], "text": "This Pokemon also does 10 damage to itself."})]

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
                yield from reduce_recoil_damage(self, 10, state)
            yield from trigger_powerglass_if_equipped(self, player, state)
            ptcg_utils.next_turn(state)


class PFL061MegaSharpedoEX(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "PFL"
        self.number = "061"
        self.id = "PFL-061"
        self.name = "Mega Sharpedo ex"
        self.hp = 330
        self.max_hp = 330
        self.pokemonType = PokemonType.EX
        self.pokemonRule = PokemonRule.NONE
        self.is_mega_ex = True
        self.stage = Stage.STAGE_1
        self.cardType = CardType.DARK
        self.retreat = []
        self.weakness = [CardType.GRASS]
        self.resistance = []
        self.prize = 3
        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Carvanha"]
        self.evolved = []
        self.attacks = [
            Attack({"name": "Greedy Fang", "damage": 70, "cost": [CardType.DARK], "text": "Draw 2 cards."}),
            Attack({"name": "Hungry Jaws", "damage": 120, "cost": [CardType.DARK, CardType.DARK], "text": "If this Pokemon has any damage counters on it, this attack does 150 more damage."}),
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
            if action.attack.name == "Greedy Fang":
                yield from reduce_attack_action(action, state, auto_end_turn=False)
                draw_n = min(2, len(player.left))
                if draw_n > 0:
                    ptcg_utils.move_cards(player.left[:draw_n], (player.id, CardPosition.LEFT), (player.id, CardPosition.HAND), state)
                yield from trigger_powerglass_if_equipped(self, player, state)
                ptcg_utils.next_turn(state)
            elif action.attack.name == "Hungry Jaws":
                dmg = 270 if int(self.hp) < pokemon_max_hp(self) else 120
                dyn = Attack({"name": "Hungry Jaws", "damage": dmg, "cost": list(action.attack.cost), "text": action.attack.text})
                yield from reduce_attack_action(AttackAction(state.turn, self, dyn, action.target), state)
            else:
                yield from reduce_attack_action(action, state)


class PFL067Toxel(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "PFL"
        self.number = "067"
        self.id = "PFL-067"
        self.name = "Toxel"
        self.hp = 70
        self.max_hp = 70
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.BASIC
        self.cardType = CardType.DARK
        self.retreat = [CardType.COLORLESS]
        self.weakness = [CardType.FIGHTING]
        self.resistance = []
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = []
        self.evolved = []
        self.attacks = [
            Attack({"name": "Call for Family", "damage": 0, "cost": [CardType.DARK], "text": "Search your deck for up to 2 Basic Pokemon and put them onto your Bench. Then, shuffle your deck."}),
            Attack({"name": "Playful Kick", "damage": 20, "cost": [CardType.DARK, CardType.COLORLESS], "text": ""}),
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
                        tips=f"Call for Family: Choose up to {max_pick} Basic Pokemon to Bench.",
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


class PFL068Toxtricity(PokemonCard):
    def __init__(self) -> None:
        super().__init__()
        self.set_name = "PFL"
        self.number = "068"
        self.id = "PFL-068"
        self.name = "Toxtricity"
        self.hp = 140
        self.max_hp = 140
        self.pokemonType = PokemonType.NORMAL
        self.pokemonRule = PokemonRule.NONE
        self.stage = Stage.STAGE_1
        self.cardType = CardType.DARK
        self.retreat = [CardType.COLORLESS, CardType.COLORLESS]
        self.weakness = [CardType.FIGHTING]
        self.resistance = []
        self.prize = 1
        self.energy = []
        self.attachment = []
        self.evolveFrom = ["Toxel"]
        self.evolved = []
        self.abilityUsed = False
        self.ability = [
            ActiveAbility(
                {
                    "name": "Sinister Surge",
                    "abilityType": AbilityType.ACTIVE_ABILITY,
                    "onceUsedPerTurn": True,
                    "text": "Once during your turn, search your deck for a Basic Darkness Energy and attach it to 1 of your Benched Darkness Pokemon. If you do, place 2 damage counters on that Pokemon.",
                }
            )
        ]
        self.attacks = [Attack({"name": "Gentle Slap", "damage": 100, "cost": [CardType.DARK, CardType.DARK, CardType.COLORLESS], "text": ""})]

    def get_actions(self, state):
        actions = []
        player = current_player(state)
        if self.position == PokemonPosition.ACTIVE and not _is_all_attacks_locked(self, state):
            for atk in self.attacks:
                if check_energy(list(atk.cost), list(self.energy)):
                    for tgt in opponent_active(state):
                        actions.append(AttackAction(state.turn, self, atk, tgt))
        has_dark_bench = any(m.cardType == CardType.DARK for m in player.bench)
        if not self.abilityUsed and has_dark_bench and len(player.left) > 0:
            actions.append(UseAbilityAction(state.turn, self, self.ability[0]))
        return actions

    def reduce_action(self, action, state):
        if isinstance(action, EvolvePokemonAction):
            ptcg_reducer.reduce_evolve_pokemon_action(action, state)
        elif isinstance(action, AttackAction):
            yield from reduce_attack_action(action, state)
        elif isinstance(action, UseAbilityAction):
            player = current_player(state)
            opp = opponent_player(state)
            dark_es = [
                c
                for c in player.left
                if c.superType == SuperType.ENERGY and c.energyType == EnergyType.BASIC and c.cardType == CardType.DARK
            ]
            dark_bench = [m for m in player.bench if m.cardType == CardType.DARK]
            if dark_es and dark_bench:
                e_spec = choose_card_actions(
                    player.id,
                    player.id,
                    0,
                    1,
                    dark_es,
                    tips="Sinister Surge: Choose up to 1 Basic Darkness Energy from deck to attach to a Benched Darkness Pokemon.",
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
                        dark_bench,
                        indexed=True,
                        tips="Sinister Surge: Choose 1 Benched Darkness Pokemon (takes 2 damage counters).",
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
                    shuffle_cards(player.left, state)
                    tgt.hp = int(tgt.hp) - 20
                    if tgt.hp <= 0 and tgt in player.bench:
                        saved_turn = state.turn
                        state.turn = opp.id
                        try:
                            yield from _handle_knockout(tgt, opp, player, state)
                        finally:
                            state.turn = saved_turn
                else:
                    shuffle_cards(player.left, state)
            else:
                shuffle_cards(player.left, state)
            self.abilityUsed = True
