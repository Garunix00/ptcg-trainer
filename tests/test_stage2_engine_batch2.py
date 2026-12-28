import json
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

from ptcg.core.action import (
    AttackAction,
    PlayPokemonAction,
    PutStadiumAction,
    UseItemAction,
    UseSupporterAction,
)
from ptcg.core.card_registry import registry
from ptcg.core.deck import Deck
from ptcg.core.enums import CardPosition, CardType, PlayerId, PokemonPosition
from ptcg.core.envs import PokemonTCG
from ptcg.core.player import Player
from ptcg.core.state import State
from src.cards.registry_bridge import build_coverage_report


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
    stadium=None,
    seed=42,
):
    dummy = registry.get("SVE-002")
    p1 = Player(Deck([dummy() for _ in range(60)]))
    p2 = Player(Deck([dummy() for _ in range(60)]))
    p1.id = PlayerId.PLAYER1
    p2.id = PlayerId.PLAYER2

    def _place(player, active, bench, hand, left, discard, prize):
        player.active = list(active or [])
        player.bench = list(bench or [])
        player.hand = list(hand or [])
        player.left = list(left or [dummy() for _ in range(10)])
        player.discard = list(discard or [])
        player.prize = list(prize or [dummy() for _ in range(6)])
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
        player.stadiumPlayedTurn = False

    _place(p1, p1_active, p1_bench, p1_hand, p1_left, p1_discard, p1_prize)
    _place(p2, p2_active, p2_bench, p2_hand, p2_left, p2_discard, p2_prize)
    state = State(p1, p2, rng=random.Random(seed))
    state.turn = PlayerId.PLAYER1
    state.stadium = list(stadium or [])
    return state


def _drive(gen, chooser=lambda avail: avail[0]):
    result = next(gen)
    while True:
        _obs, _reward, _done, info = result
        choice = chooser(info["raw_available_actions"])
        try:
            result = gen.send(choice)
        except StopIteration:
            return


def test_meowth_ex_last_ditch_catch_limit_and_tuck_tail() -> None:
    m1 = registry.get("POR-062")()
    m2 = registry.get("POR-062")()
    boss = registry.get("PAL-265")()
    judge = registry.get("POR-076")()
    active_dreepy = registry.get("TWM-128")()
    opp = registry.get("TWM-130")()

    state = _make_state(
        p1_active=[active_dreepy],
        p1_hand=[m1, m2],
        p1_left=[boss, judge] + [registry.get("SVE-002")() for _ in range(5)],
        p2_active=[opp],
    )

    # Playing m1 to bench triggers Last-Ditch Catch -> pick Boss's Orders
    play1 = PlayPokemonAction(PlayerId.PLAYER1, m1, PokemonPosition.BENCH)
    _drive(
        m1.reduce_action(play1, state),
        chooser=lambda avail: next((a for a in avail if a.chosen and a.chosen[0] is boss), avail[0]),
    )
    assert boss in state.player1.hand
    assert state.player1.onceUsedTurn.get("Last-Ditch Catch") is True

    # Playing m2 to bench in same turn must NOT trigger a second Last-Ditch Catch
    play2 = PlayPokemonAction(PlayerId.PLAYER1, m2, PokemonPosition.BENCH)
    list(m2.reduce_action(play2, state))
    assert judge in state.player1.left

    # Tuck Tail deals 60, returns Meowth ex + attached energy to hand, and promotes bench
    att_e = registry.get("SVE-002")()
    m_atk = registry.get("POR-062")()
    m_atk.energy = [CardType.FIRE, CardType.FIRE, CardType.FIRE]
    m_atk.attachment = [att_e]
    bench_mon = registry.get("TWM-128")()
    st2 = _make_state(p1_active=[m_atk], p1_bench=[bench_mon], p2_active=[registry.get("TWM-130")()])
    tuck = [a for a in m_atk.get_actions(st2) if a.attack.name == "Tuck Tail"][0]
    _drive(m_atk.reduce_action(tuck, st2))
    assert st2.player2.active[0].hp == 260
    assert st2.player1.active[0] is bench_mon
    hand_names = [c.name for c in st2.player1.hand]
    assert "Meowth ex" in hand_names
    assert "Fire Energy" in hand_names


def test_shaymin_flower_curtain_blocks_non_rule_box_damage_only() -> None:
    fez = registry.get("ASC-142")()
    fez.energy = [CardType.DARK, CardType.DARK, CardType.DARK]

    opp_active = registry.get("TWM-130")()
    opp_dreepy = registry.get("TWM-128")()   # No Rule Box -> protected on bench
    opp_meowth = registry.get("POR-062")()   # Pokemon ex (Rule Box) -> NOT protected
    opp_shaymin = registry.get("DRI-010")()  # Protects bench non-Rule-Box

    state = _make_state(
        p1_active=[fez],
        p2_active=[opp_active],
        p2_bench=[opp_dreepy, opp_meowth, opp_shaymin],
    )

    # 1. Cruel Arrow at Benched Dreepy -> 0 damage (blocked by Shaymin)
    atk1 = [a for a in fez.get_actions(state) if isinstance(a, AttackAction)][0]
    _drive(
        fez.reduce_action(atk1, state),
        chooser=lambda avail: next((a for a in avail if a.chosen and a.chosen[0] is opp_dreepy), avail[0]),
    )
    assert opp_dreepy.hp == 70

    # 2. Cruel Arrow at Benched Meowth ex -> 100 damage (has Rule Box!)
    state.turn = PlayerId.PLAYER1
    atk2 = [a for a in fez.get_actions(state) if isinstance(a, AttackAction)][0]
    _drive(
        fez.reduce_action(atk2, state),
        chooser=lambda avail: next((a for a in avail if a.chosen and a.chosen[0] is opp_meowth), avail[0]),
    )
    assert opp_meowth.hp == 70

    # 3. Dragapult ex Phantom Dive places damage counters (NOT attack damage) -> Shaymin does NOT block!
    pult = registry.get("TWM-130")()
    pult.energy = [CardType.FIRE, CardType.PSYCHIC]
    st_dive = _make_state(
        p1_active=[pult],
        p2_active=[registry.get("TWM-130")()],
        p2_bench=[registry.get("TWM-128")(), registry.get("DRI-010")()],
    )
    target_dreepy = st_dive.player2.bench[0]
    dive = [a for a in pult.get_actions(st_dive) if a.attack.name == "Phantom Dive"][0]
    _drive(
        pult.reduce_action(dive, st_dive),
        chooser=lambda avail: next((a for a in avail if a.chosen and a.chosen[0] is target_dreepy), avail[0]),
    )
    assert target_dreepy.hp == 10  # Took all 6 damage counters (60)


def test_rosas_encouragement_prizes_and_stage2_attaching() -> None:
    rosa = registry.get("POR-084")()
    pult = registry.get("TWM-130")()  # Stage 2
    dreepy = registry.get("TWM-128")()  # Basic
    e1 = registry.get("SVE-002")()
    e2 = registry.get("SVE-005")()

    # Tied prizes (6 vs 6) -> NOT playable
    st_tied = _make_state(
        p1_active=[pult],
        p1_bench=[dreepy],
        p1_hand=[rosa],
        p1_discard=[e1, e2],
        p1_prize=[registry.get("SVE-002")() for _ in range(6)],
        p2_active=[registry.get("TWM-128")()],
        p2_prize=[registry.get("SVE-002")() for _ in range(6)],
    )
    assert rosa.get_actions(st_tied) == []

    # Behind on prizes (6 vs 4) -> playable and attaches up to 2 Basic Energy to Stage 2 only
    st_behind = _make_state(
        p1_active=[pult],
        p1_bench=[dreepy],
        p1_hand=[rosa],
        p1_discard=[e1, e2],
        p1_prize=[registry.get("SVE-002")() for _ in range(6)],
        p2_active=[registry.get("TWM-128")()],
        p2_prize=[registry.get("SVE-002")() for _ in range(4)],
    )
    act = rosa.get_actions(st_behind)[0]
    _drive(
        rosa.reduce_action(act, st_behind),
        chooser=lambda avail: max(avail, key=lambda a: len(a.chosen)),
    )
    assert CardType.FIRE in pult.energy and CardType.PSYCHIC in pult.energy
    assert len(pult.attachment) == 2
    assert st_behind.player1.supporterPlayedTurn is True


def test_judge_and_poke_pad_rules() -> None:
    judge = registry.get("POR-076")()
    st = _make_state(
        p1_active=[registry.get("TWM-128")()],
        p1_hand=[judge, registry.get("SVE-002")(), registry.get("SVE-005")()],
        p1_left=[registry.get("SVE-002")() for _ in range(10)],
        p2_active=[registry.get("TWM-128")()],
        p2_hand=[registry.get("SVE-002")() for _ in range(7)],
        p2_left=[registry.get("SVE-002")() for _ in range(10)],
    )
    judge.reduce_action(judge.get_actions(st)[0], st)
    assert len(st.player1.hand) == 4
    assert len(st.player2.hand) == 4
    assert st.player1.supporterPlayedTurn is True

    # Pok? Pad excludes Pok?mon ex (Rule Box) and finds Drakloak (non-Rule-Box)
    pad = registry.get("POR-081")()
    drak = registry.get("TWM-129")()
    pult = registry.get("TWM-130")()
    meowth = registry.get("POR-062")()
    st_pad = _make_state(
        p1_active=[registry.get("TWM-128")()],
        p1_hand=[pad],
        p1_left=[pult, meowth, drak],
        p2_active=[registry.get("TWM-128")()],
    )
    seen_candidates = []

    def _inspect_and_pick(avail):
        for a in avail:
            seen_candidates.extend(a.chosen)
        return next((a for a in avail if a.chosen and a.chosen[0] is drak), avail[0])

    _drive(pad.reduce_action(pad.get_actions(st_pad)[0], st_pad), chooser=_inspect_and_pick)
    assert drak in st_pad.player1.hand
    assert pult not in seen_candidates and meowth not in seen_candidates


def test_crushing_hammer_heads_and_no_energy_gate() -> None:
    hammer = registry.get("POR-071")()
    opp = registry.get("TWM-130")()
    st_no_e = _make_state(p1_active=[registry.get("TWM-128")()], p1_hand=[hammer], p2_active=[opp])
    assert hammer.get_actions(st_no_e) == []

    # Find deterministic seed that flips heads and verify energy discarded
    heads_verified = False
    for s in range(25):
        h = registry.get("POR-071")()
        o = registry.get("TWM-130")()
        e_card = registry.get("SVE-002")()
        o.attachment = [e_card]
        o.energy = [CardType.FIRE]
        st = _make_state(p1_active=[registry.get("TWM-128")()], p1_hand=[h], p2_active=[o], seed=s)
        _drive_or_run = h.reduce_action(h.get_actions(st)[0], st)
        try:
            _drive(_drive_or_run)
        except StopIteration:
            pass
        if len(o.attachment) == 0:
            assert CardType.FIRE not in o.energy
            assert e_card in st.player2.discard
            heads_verified = True
            break
    assert heads_verified


def test_risky_ruins_triggers_on_non_dark_basics_from_hand_and_poffin() -> None:
    ruins = registry.get("MEG-127")()
    dreepy_hand = registry.get("TWM-128")()
    fez_hand = registry.get("ASC-142")()
    poffin = registry.get("TEF-144")()
    budew_deck = registry.get("ASC-016")()

    st = _make_state(
        p1_active=[registry.get("TWM-128")()],
        p1_hand=[ruins, dreepy_hand, fez_hand, poffin],
        p1_left=[budew_deck] + [registry.get("SVE-002")() for _ in range(5)],
        p2_active=[registry.get("TWM-128")()],
    )

    # Put Risky Ruins into play
    list(ruins.reduce_action(ruins.get_actions(st)[0], st))
    assert ruins in st.stadium

    # 1. Play Dreepy (Dragon Basic) from hand to Bench -> takes 20 damage (70 -> 50)
    list(dreepy_hand.reduce_action(PlayPokemonAction(PlayerId.PLAYER1, dreepy_hand, PokemonPosition.BENCH), st))
    assert dreepy_hand.hp == 50

    # 2. Play Fezandipiti ex (Darkness Basic) from hand to Bench -> 0 damage (210 -> 210)
    list(fez_hand.reduce_action(PlayPokemonAction(PlayerId.PLAYER1, fez_hand, PokemonPosition.BENCH), st))
    assert fez_hand.hp == 210

    # 3. Bench Budew (Grass Basic, 30 HP) via Buddy-Buddy Poffin -> takes 20 damage (30 -> 10)
    _drive(
        poffin.reduce_action(poffin.get_actions(st)[0], st),
        chooser=lambda avail: next((a for a in avail if a.chosen and a.chosen[0] is budew_deck), avail[0]),
    )
    assert budew_deck.hp == 10


def test_dragapult_deck_is_100_percent_playable_and_runs_clean_games() -> None:
    fmt = ROOT / "config" / "formats" / "standard_2026_27.json"
    rep = build_coverage_report("dragapult_ex_las_vegas", format_path=fmt)
    assert rep.legal_to_play is True
    assert rep.todo_entries == []
    assert rep.unverified_engine_entries == []

    # Load full 60-card Dragapult ex decklist into real PokemonTCG and play 5 random mirror games
    decks = json.loads((ROOT / "config" / "decks" / "stage2_matchup.json").read_text(encoding="utf-8"))
    lines = [f"{qty} {name} {sc} {num}" for qty, name, sc, num in decks["dragapult_ex_las_vegas"]["cards"]]

    for seed in range(100, 105):
        rng = random.Random(seed)
        env = PokemonTCG(seed=seed, deck1=lines, deck2=lines, record_game=False)
        _obs, _r, done, info = env.reset()
        steps = 0
        while not done and steps < 1000:
            avail = info["raw_available_actions"]
            assert avail, f"Empty action list at step {steps} (seed={seed})"
            _obs, _r, done, info = env.step(rng.choice(avail))
            steps += 1
        assert steps > 0
