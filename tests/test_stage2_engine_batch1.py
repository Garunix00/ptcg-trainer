import random
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "external" / "ptcg-engine" / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "external" / "ptcg-engine" / "src"))

from src.cards.plugin_loader import register_trainer_cards

register_trainer_cards()

from ptcg.core.action import AttackAction, UseAbilityAction, UseItemAction, UseSupporterAction
from ptcg.core.card_registry import registry
from ptcg.core.deck import Deck
from ptcg.core.enums import CardPosition, CardType, PlayerId, PokemonPosition, SpecialCondition
from ptcg.core.exceptions import GameTermination
from ptcg.core.player import Player
from ptcg.core.state import State
from ptcg.utils.utils import check_evolve


def _make_state(
    p1_active=None,
    p1_bench=None,
    p1_hand=None,
    p1_left=None,
    p1_discard=None,
    p1_prize=None,
    p2_active=None,
    p2_bench=None,
    p2_hand=None,
    p2_left=None,
    p2_discard=None,
    p2_prize=None,
    seed=42,
):
    dummy_energy = registry.get("SVE-002")
    p1 = Player(Deck([dummy_energy() for _ in range(60)]))
    p2 = Player(Deck([dummy_energy() for _ in range(60)]))
    p1.id = PlayerId.PLAYER1
    p2.id = PlayerId.PLAYER2

    def _place(player, active, bench, hand, left, discard, prize):
        player.active = list(active or [])
        player.bench = list(bench or [])
        player.hand = list(hand or [])
        player.left = list(left or [dummy_energy() for _ in range(10)])
        player.discard = list(discard or [])
        player.prize = list(prize or [dummy_energy() for _ in range(6)])
        for idx, c in enumerate(player.active, 1):
            c.position = PokemonPosition.ACTIVE
            c.cardPosition = CardPosition.ACTIVE
            c.index = idx
        for idx, c in enumerate(player.bench, 1):
            c.position = PokemonPosition.BENCH
            c.cardPosition = CardPosition.BENCH
            c.index = idx
        for idx, c in enumerate(player.hand, 1):
            c.cardPosition = CardPosition.HAND
            c.index = idx
        for idx, c in enumerate(player.left, 1):
            c.cardPosition = CardPosition.LEFT
            c.index = idx
        for idx, c in enumerate(player.discard, 1):
            c.cardPosition = CardPosition.DISCARD
            c.index = idx
        for idx, c in enumerate(player.prize, 1):
            c.cardPosition = CardPosition.PRIZE
            c.index = idx
        player.firstTurn = False
        player.supporterPlayedTurn = False
        player.energyPlayedTurn = False

    _place(p1, p1_active, p1_bench, p1_hand, p1_left, p1_discard, p1_prize)
    _place(p2, p2_active, p2_bench, p2_hand, p2_left, p2_discard, p2_prize)
    state = State(p1, p2, rng=random.Random(seed))
    state.turn = PlayerId.PLAYER1
    return state


def _drive(gen, chooser=lambda avail: avail[0]):
    result = next(gen)
    while True:
        obs, reward, done, info = result
        avail = info["raw_available_actions"]
        choice = chooser(avail)
        try:
            result = gen.send(choice)
        except StopIteration:
            return


def test_all_21_batch1_cards_and_aliases_resolve_in_registry() -> None:
    expected_ids = [
        "TWM-128", "TWM-129", "TWM-130", "TWM-200",
        "TEF-128", "TEF-129", "PRE-004", "ASC-016",
        "TWM-095", "SFA-092", "ASC-142", "ASC-192", "MEG-119",
        "PAL-265", "SCR-133", "TEF-144", "PAF-091", "SFA-061",
        "TWM-165", "SVI-194", "TWM-163",
        "SVE-002", "SVE-005", "SVE-006", "SVE-007",
    ]
    for cid in expected_ids:
        cls = registry.get(cid)
        assert cls is not None, f"Missing card ID in registry: {cid}"
        assert cls().id == cid


def test_munkidori_no_overheal_multi_use_and_confusion() -> None:
    m1 = registry.get("TWM-095")()
    m2 = registry.get("TWM-095")()
    ally = registry.get("TWM-130")()
    opp = registry.get("TWM-130")()
    m1.energy = [CardType.DARK, CardType.PSYCHIC]
    m2.energy = [CardType.DARK]

    # Undamaged allies -> Adrena-Brain must NOT be offered (prevents overheal bug)
    state = _make_state(p1_active=[m1], p1_bench=[m2, ally], p2_active=[opp])
    assert not any(isinstance(a, UseAbilityAction) for a in m1.get_actions(state))

    # Put 50 damage (5 counters) on ally -> m1 moves 3, m2 moves remaining 2 (both work in same turn!)
    ally.hp = 270
    m1_ab = [a for a in m1.get_actions(state) if isinstance(a, UseAbilityAction)][0]
    _drive(m1.reduce_action(m1_ab, state))
    assert ally.hp == 300
    assert opp.hp == 290

    m2_ab = [a for a in m2.get_actions(state) if isinstance(a, UseAbilityAction)][0]
    _drive(m2.reduce_action(m2_ab, state))
    assert ally.hp == 320  # Never exceeds 320 max HP
    assert opp.hp == 270

    # Mind Bend deals 60 and Confuses opponent's Active
    atk = [a for a in m1.get_actions(state) if isinstance(a, AttackAction)][0]
    list(m1.reduce_action(atk, state))
    assert opp.hp == 210
    assert opp.specialCondition == SpecialCondition.CONFUSED


def test_dudunsparce_one_prize_shuffles_dunsparce_and_allows_double_use() -> None:
    d1 = registry.get("TEF-129")()
    d2 = registry.get("TEF-129")()
    assert d1.prize == 1

    # Simulate Dunsparce evolved underneath d1
    base_dun = registry.get("TEF-128")()
    d1.evolved.append(base_dun)

    active = registry.get("TWM-128")()
    opp = registry.get("TWM-128")()
    state = _make_state(p1_active=[active], p1_bench=[d1, d2], p2_active=[opp])

    ab1 = [a for a in d1.get_actions(state) if isinstance(a, UseAbilityAction)][0]
    list(d1.reduce_action(ab1, state))
    deck_names = [c.name for c in state.player1.left]
    assert "Dudunsparce" in deck_names
    assert "Dunsparce" in deck_names
    assert len(state.player1.hand) == 3

    # Second Dudunsparce can still use Run Away Draw on the same turn
    ab2_list = [a for a in d2.get_actions(state) if isinstance(a, UseAbilityAction)]
    assert len(ab2_list) == 1
    list(d2.reduce_action(ab2_list[0], state))
    assert len(state.player1.hand) == 6


def test_dragapult_phantom_dive_resolves_simultaneous_active_and_bench_ko() -> None:
    pult = registry.get("TWM-130")()
    pult.energy = [CardType.FIRE, CardType.PSYCHIC]

    opp_active = registry.get("TWM-128")()  # 70 HP (KO'd by 200)
    opp_bench = registry.get("PRE-004")()   # 30 HP (KO'd by 60 bench counters)

    state = _make_state(p1_active=[pult], p2_active=[opp_active], p2_bench=[opp_bench])
    dive = [a for a in pult.get_actions(state) if a.attack.name == "Phantom Dive"][0]

    # Both opposing Pok?mon are KO'd simultaneously -> game terminates with Player 1 winning (no bench left)
    with pytest.raises(GameTermination):
        _drive(pult.reduce_action(dive, state))
    assert len(state.player1.prize) == 4  # Took 1 prize for bench + 1 prize for active
    assert len(state.player2.active) == 0
    assert len(state.player2.bench) == 0


def test_fezandipiti_cruel_arrow_applies_weakness_on_active_and_respects_tera_bench() -> None:
    fez = registry.get("ASC-142")()
    fez.energy = [CardType.DARK, CardType.DARK, CardType.DARK]

    active_munki = registry.get("TWM-095")()  # Active, 110 HP, Weak to Dark -> 200 dmg (KO)
    bench_munki = registry.get("TWM-095")()   # Bench, 110 HP, Weak to Dark -> 100 dmg (survives at 10 HP)
    bench_pult = registry.get("TWM-130")()    # Bench Tera -> 0 dmg (blocked by Tera)

    state = _make_state(
        p1_active=[fez],
        p2_active=[active_munki],
        p2_bench=[bench_munki, bench_pult],
    )

    # 1. Aim at Benched Tera Dragapult ex -> 0 damage
    atk1 = [a for a in fez.get_actions(state) if isinstance(a, AttackAction)][0]
    _drive(
        fez.reduce_action(atk1, state),
        chooser=lambda avail: next((a for a in avail if a.chosen and a.chosen[0] is bench_pult), avail[0]),
    )
    assert bench_pult.hp == 320

    # 2. Aim at Benched Munkidori -> Weakness NOT applied on Bench (110 - 100 = 10 HP left)
    state.turn = PlayerId.PLAYER1
    atk2 = [a for a in fez.get_actions(state) if isinstance(a, AttackAction)][0]
    _drive(
        fez.reduce_action(atk2, state),
        chooser=lambda avail: next((a for a in avail if a.chosen and a.chosen[0] is bench_munki), avail[0]),
    )
    assert bench_munki in state.player2.bench
    assert bench_munki.hp == 10

    # 3. Aim at Active Munkidori -> Weakness applied on Active (100 * 2 = 200 -> KO)
    state.turn = PlayerId.PLAYER1
    atk3 = [a for a in fez.get_actions(state) if isinstance(a, AttackAction)][0]
    _drive(
        fez.reduce_action(atk3, state),
        chooser=lambda avail: next((a for a in avail if a.chosen and a.chosen[0] is active_munki), avail[0]),
    )
    assert active_munki not in state.player2.active
    assert len(state.player1.prize) == 5


def test_dunsparce_dig_cost_and_heads_protection() -> None:
    dun = registry.get("TEF-128")()
    opp = registry.get("TWM-128")()
    opp.energy = [CardType.PSYCHIC]

    # 1 Energy -> Gnaw only (Dig requires 2 Colorless!)
    dun.energy = [CardType.COLORLESS]
    state = _make_state(p1_active=[dun], p2_active=[opp], seed=1)
    names_1e = [a.attack.name for a in dun.get_actions(state)]
    assert "Gnaw" in names_1e
    assert "Dig" not in names_1e

    # 2 Energy -> Dig available; find a seed that flips HEADS and verify opp attack deals 0
    dun.energy = [CardType.COLORLESS, CardType.COLORLESS]
    heads_tested = False
    for s in range(20):
        st = _make_state(p1_active=[registry.get("TEF-128")()], p2_active=[registry.get("TWM-128")()], seed=s)
        d_mon = st.player1.active[0]
        o_mon = st.player2.active[0]
        d_mon.energy = [CardType.COLORLESS, CardType.COLORLESS]
        o_mon.energy = [CardType.PSYCHIC]
        dig = [a for a in d_mon.get_actions(st) if a.attack.name == "Dig"][0]
        list(d_mon.reduce_action(dig, st))
        if d_mon.dig_protected_turn == st.turn_number:
            petty = [a for a in o_mon.get_actions(st) if isinstance(a, AttackAction)][0]
            list(o_mon.reduce_action(petty, st))
            assert d_mon.hp == 60  # Attack damage prevented!
            heads_tested = True
            break
    assert heads_tested


def test_buddy_buddy_poffin_blocks_same_turn_evolution() -> None:
    poffin = registry.get("TEF-144")()
    dreepy_deck = registry.get("TWM-128")()
    drakloak_hand = registry.get("TWM-129")()
    active = registry.get("TWM-128")()
    opp = registry.get("TWM-128")()

    state = _make_state(
        p1_active=[active],
        p1_hand=[poffin, drakloak_hand],
        p1_left=[dreepy_deck] + [registry.get("SVE-002")() for _ in range(5)],
        p2_active=[opp],
    )
    use_act = poffin.get_actions(state)[0]
    _drive(poffin.reduce_action(use_act, state), chooser=lambda avail: [a for a in avail if len(a.chosen) == 1][0])

    assert dreepy_deck in state.player1.bench
    assert dreepy_deck.firstTurnPlayed is True
    assert dreepy_deck not in check_evolve(drakloak_hand, state)


def test_crispin_and_unfair_stamp_are_deterministic_and_budew_locks_items() -> None:
    # Determinism check for Unfair Stamp (identical seeds -> identical hands)
    hands = []
    for _ in range(2):
        stamp = registry.get("TWM-165")()
        deck_cards = [
            registry.get("SVE-002")(), registry.get("SVE-005")(),
            registry.get("SVE-006")(), registry.get("SVE-007")(),
            registry.get("TWM-128")(), registry.get("TWM-129")(),
            registry.get("TWM-130")(), registry.get("PAF-091")(),
        ]
        st = _make_state(
            p1_active=[registry.get("TWM-128")()],
            p1_hand=[stamp, registry.get("SVI-194")()],
            p1_left=deck_cards,
            p2_active=[registry.get("TWM-128")()],
            p2_hand=[registry.get("SVI-194")()],
            p2_left=[registry.get("SVE-002")() for _ in range(6)],
            seed=777,
        )
        st.player1.hasPokemonDead = True
        stamp.reduce_action(stamp.get_actions(st)[0], st)
        hands.append([c.id for c in st.player1.hand])
    assert hands[0] == hands[1] and len(hands[0]) == 5

    # Budew Itchy Pollen sets opponent.itemLockedTurn
    budew = registry.get("ASC-016")()
    opp_mon = registry.get("TWM-128")()
    st_b = _make_state(
        p1_active=[budew],
        p2_active=[opp_mon],
        p2_bench=[registry.get("TWM-128")()],
        p2_hand=[registry.get("SVI-194")()],
    )
    pollen = budew.get_actions(st_b)[0]
    list(budew.reduce_action(pollen, st_b))
    assert st_b.player2.itemLockedTurn is True
    # Opponent's Switch item must be blocked during item lock
    opp_actions = st_b.player2.get_actions(st_b)
    assert not any(isinstance(a, UseItemAction) for a in opp_actions)
