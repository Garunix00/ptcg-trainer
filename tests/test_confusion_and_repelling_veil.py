from __future__ import annotations

import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ptcg.core.action import AttackAction, UseAbilityAction
from ptcg.core.card_registry import registry
from ptcg.core.deck import Deck
from ptcg.core.enums import CardPosition, CardType, Coin, PlayerId, PokemonPosition, SpecialCondition
from ptcg.core.player import Player
from ptcg.core.state import State

from src.cards.plugin_loader import register_trainer_cards
from src.engine_adapter.match_adapter import EngineSession, load_config_deck_lines
from src.web.session_manager import _extract_coin_flips


def _base_state(seed: int = 42):
    register_trainer_cards()
    d_e = registry.get("SVE-007")
    p1 = Player(Deck([d_e() for _ in range(60)]))
    p2 = Player(Deck([d_e() for _ in range(60)]))
    p1.id, p2.id = PlayerId.PLAYER1, PlayerId.PLAYER2
    p1.firstTurn = False
    p2.firstTurn = False
    for pl in (p1, p2):
        pl.left = [d_e() for _ in range(10)]
        for i, c in enumerate(pl.left, 1):
            c.cardPosition, c.index = CardPosition.LEFT, i
        pl.prize = [d_e() for _ in range(6)]
        for i, c in enumerate(pl.prize, 1):
            c.cardPosition, c.index = CardPosition.PRIZE, i
    state = State(p1, p2, rng=random.Random(seed))
    state.turn = PlayerId.PLAYER1
    state.turn_number = 2
    state.auto_events = []
    return p1, p2, state


def test_munkidori_mind_bend_confuses_honchkrow_and_enforces_confusion_flip() -> None:
    p1, p2, state = _base_state(seed=10)
    p_e = registry.get("SVE-005")
    d_e = registry.get("SVE-007")

    munki = registry.get("TWM-095")()
    munki.energy = [CardType.PSYCHIC, CardType.DARK]
    munki.attachment = [p_e(), d_e()]
    munki.position, munki.cardPosition, munki.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1

    honch = registry.get("ASC-127")()  # Team Rocket's Honchkrow (Stage 1, 130 HP)
    honch.energy = [CardType.DARK, CardType.COLORLESS, CardType.COLORLESS]
    honch.attachment = [d_e(), d_e(), d_e()]
    honch.position, honch.cardPosition, honch.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1

    # Also put Team Rocket's Articuno on P2's bench: Stage 1 Honchkrow is NOT protected by Repelling Veil!
    arti = registry.get("DRI-051")()
    arti.position, arti.cardPosition, arti.index = PokemonPosition.BENCH, CardPosition.BENCH, 1

    p1.active = [munki]
    p2.active = [honch]
    p2.bench = [arti]

    # 1. Munkidori uses Mind Bend on Honchkrow -> 60 dmg + CONFUSED in specialConditions
    mind_bend = next(a for a in munki.get_actions(state) if a.attack.name == "Mind Bend")
    list(munki.reduce_action(mind_bend, state))
    assert honch.hp == 70
    assert SpecialCondition.CONFUSED in honch.specialConditions
    assert state.turn == PlayerId.PLAYER2

    # 2. Find a seed that flips TAILS on Confusion: Hammer In must fail, deal 0 to Munkidori, and deal 30 self-damage!
    tails_seed = next(s for s in range(1, 50) if random.Random(s).randint(0, 1) == 1)
    state.rng = random.Random(tails_seed)
    state.auto_events = []
    hammer_in = next(a for a in honch.get_actions(state) if a.attack.name == "Hammer In")
    list(honch.reduce_action(hammer_in, state))
    assert munki.hp == 110
    assert honch.hp == 40
    assert state.turn == PlayerId.PLAYER1
    flip = _extract_coin_flips(state.auto_events, turn_num=3, actor_tag="AI", context_label="Hammer In", seq=1)
    assert flip is not None and flip["results"] == ["TAILS"]
    assert "confusion" in flip["text"].lower()

    # 3. Find a seed that flips HEADS on Confusion: Hammer In proceeds normally!
    heads_seed = next(s for s in range(1, 50) if random.Random(s).randint(0, 1) == 0)
    munki.hp = 300
    munki.max_hp = 300
    state.turn = PlayerId.PLAYER2
    state.rng = random.Random(heads_seed)
    state.auto_events = []
    hammer_in2 = next(a for a in honch.get_actions(state) if a.attack.name == "Hammer In")
    list(honch.reduce_action(hammer_in2, state))
    assert munki.hp == 100  # 300 - (100 * 2 Dark Weakness)
    assert honch.hp == 40
    flip2 = _extract_coin_flips(state.auto_events, turn_num=4, actor_tag="AI", context_label="Hammer In", seq=2)
    assert flip2 is not None and flip2["results"] == ["HEADS"]


def test_repelling_veil_blocks_mind_bend_confusion_on_basic_team_rocket() -> None:
    p1, p2, state = _base_state(seed=20)
    p_e = registry.get("SVE-005")
    d_e = registry.get("SVE-007")

    munki = registry.get("TWM-095")()
    munki.energy = [CardType.PSYCHIC, CardType.DARK]
    munki.attachment = [p_e(), d_e()]
    munki.position, munki.cardPosition, munki.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1

    # Team Rocket's Articuno (Basic Team Rocket's Pokemon) has Repelling Veil
    arti = registry.get("DRI-051")()
    arti.position, arti.cardPosition, arti.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1
    p1.active = [munki]
    p2.active = [arti]

    mind_bend = next(a for a in munki.get_actions(state) if a.attack.name == "Mind Bend")
    list(munki.reduce_action(mind_bend, state))
    # Damage still applies (damage is not an effect), but Confusion MUST be prevented!
    assert arti.hp == 60
    assert SpecialCondition.CONFUSED not in arti.specialConditions


def test_repelling_veil_blocks_phantom_dive_on_basic_team_rocket_but_not_honchkrow() -> None:
    p1, p2, state = _base_state(seed=30)
    f_e = registry.get("SVE-002")
    p_e = registry.get("SVE-005")

    pult = registry.get("TWM-200")()
    pult.energy = [CardType.FIRE, CardType.PSYCHIC]
    pult.attachment = [f_e(), p_e()]
    pult.position, pult.cardPosition, pult.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1

    active_honch = registry.get("ASC-127")()
    active_honch.hp = 300  # Keep active alive to isolate bench checks
    active_honch.max_hp = 300
    active_honch.position, active_honch.cardPosition, active_honch.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1

    arti = registry.get("DRI-051")()  # Basic Team Rocket's -> protected
    pory = registry.get("DRI-153")()  # Basic Team Rocket's -> protected
    bench_honch = registry.get("ASC-127")()  # Stage 1 Team Rocket's -> NOT protected
    for idx, mon in enumerate((arti, pory, bench_honch), 1):
        mon.position, mon.cardPosition, mon.index = PokemonPosition.BENCH, CardPosition.BENCH, idx

    p1.active = [pult]
    p2.active = [active_honch]
    p2.bench = [arti, pory, bench_honch]

    pd_act = next(a for a in pult.get_actions(state) if a.attack.name == "Phantom Dive")
    gen = pult.reduce_action(pd_act, state)
    step = next(gen)
    offered_names: set[str] = set()
    while True:
        _obs, _r, _done, info = step
        avail = info["raw_available_actions"]
        for a in avail:
            for c in getattr(a, "chosen", []) or []:
                offered_names.add(c.name)
        try:
            step = gen.send(avail[0])
        except StopIteration:
            break

    # Only Stage 1 Team Rocket's Honchkrow could receive Phantom Dive counters; Basics took 0!
    assert offered_names == {"Team Rocket's Honchkrow"}
    assert arti.hp == 120
    assert pory.hp == 60
    assert bench_honch.hp == 70  # 130 - 60


def test_repelling_veil_active_articuno_still_protects_basic_bench_during_phantom_dive() -> None:
    p1, p2, state = _base_state(seed=31)
    f_e = registry.get("SVE-002")
    p_e = registry.get("SVE-005")

    pult = registry.get("TWM-200")()
    pult.energy = [CardType.FIRE, CardType.PSYCHIC]
    pult.attachment = [f_e(), p_e()]
    pult.position, pult.cardPosition, pult.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1

    # Active Team Rocket's Articuno will be KO'd by 200 dmg, but its Repelling Veil still protects Basic bench during Phantom Dive!
    active_arti = registry.get("DRI-051")()
    active_arti.position, active_arti.cardPosition, active_arti.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1
    pory = registry.get("DRI-153")()
    pory.position, pory.cardPosition, pory.index = PokemonPosition.BENCH, CardPosition.BENCH, 1

    p1.active = [pult]
    p2.active = [active_arti]
    p2.bench = [pory]

    pd_act = next(a for a in pult.get_actions(state) if a.attack.name == "Phantom Dive")
    gen = pult.reduce_action(pd_act, state)
    step = next(gen)
    while True:
        _obs, _r, _done, info = step
        avail = info["raw_available_actions"]
        try:
            step = gen.send(avail[0])
        except StopIteration:
            break

    # Porygon promoted after Articuno KO with FULL HP (0 counters placed by Phantom Dive!)
    assert p2.active[0] is pory
    assert pory.hp == 60


def test_confused_honchkrow_rocket_feathers_flips_before_discarding_in_full_env() -> None:
    d1, _ = load_config_deck_lines("rockets_honchkrow")
    d2, _ = load_config_deck_lines("dragapult_ex_las_vegas")

    # Build a custom position where P1's Active Honchkrow is Confused and has Ignition Energy + Team Rocket Supporter in hand
    spec = {
        "player_deck": "rockets_honchkrow",
        "opp_deck": "dragapult_ex_las_vegas",
        "turn_number": 4,
        "active_turn": "you",
        "your_prizes": 6,
        "opp_prizes": 6,
        "you": {
            "active": {"name": "Team Rocket's Honchkrow", "energy": ["dark", "dark"]},
            "bench": [{"name": "Team Rocket's Murkrow"}],
            "hand": ["Team Rocket's Archer"],
        },
        "opponent": {
            "active": {"name": "Munkidori"},
            "bench": [{"name": "Dragapult ex"}],
        },
    }
    sess = EngineSession(d1, d2, seed=42, mode="coaching", initial_position_spec=spec)
    state = sess.env.gamestate
    honch = state.player1.active[0]
    munki = state.player2.active[0]
    honch.specialConditions.add(SpecialCondition.CONFUSED)

    # Verify UI-masked observation surfaces CONFUSED condition!
    obs = sess.observe(PlayerId.PLAYER1)
    assert "CONFUSED" in obs["self"]["active"][0]["conditions"]

    # Force a TAILS flip on Confusion: Rocket Feathers MUST fail immediately without asking to discard Archer!
    tails_seed = next(s for s in range(1, 50) if random.Random(s).randint(0, 1) == 1)
    state.rng = random.Random(tails_seed)
    rf_idx = next(
        i
        for i, a in enumerate(sess.available_actions)
        if type(a).__name__ == "AttackAction" and a.attack.name == "Rocket Feathers"
    )
    sess.step_index(rf_idx)
    assert munki.hp == 110
    assert honch.hp == 100  # 130 - 30 self-damage
    assert any(c.name == "Team Rocket's Archer" for c in state.player1.hand)
    assert state.turn == PlayerId.PLAYER2
