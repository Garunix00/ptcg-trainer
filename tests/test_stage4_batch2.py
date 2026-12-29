import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ptcg.core.action import AttachEnergyAction, AttackAction, DiscardStadiumAction, UseAbilityAction
from ptcg.core.card_registry import registry
from ptcg.core.deck import Deck
from ptcg.core.enums import CardPosition, CardType, PlayerId, PokemonPosition
from ptcg.core.player import Player
from ptcg.core.state import State
from ptcg.utils.checker import StateChecker

from src.ai.baseline_agent import BaselineAgent
from src.cards.plugin_loader import register_trainer_cards
from src.cards.registry_bridge import build_coverage_report
from src.engine_adapter.match_adapter import EngineSession, load_config_deck_lines
from src.web.app import NewMatchRequest, api_new_match


def _drive(gen):
    step = next(gen)
    while True:
        _obs, _r, _done, info = step
        avail = info["raw_available_actions"]
        try:
            step = gen.send(avail[0])
        except StopIteration:
            break


def test_basic_box_and_slowking_100_percent_verified_in_engine() -> None:
    register_trainer_cards()
    fmt = ROOT / "config" / "formats" / "standard_2026_27.json"
    deck_file = ROOT / "config" / "decks" / "stage4_batch2.json"

    for dk in ("basic_box", "slowking"):
        rep = build_coverage_report(dk, format_path=fmt, deck_file=deck_file)
        assert rep.total_cards == 60, f"{dk} card count != 60"
        assert rep.todo_entries == [], f"{dk} missing: {rep.todo_entries}"
        assert rep.unverified_engine_entries == [], f"{dk} unverified: {rep.unverified_engine_entries}"
        assert rep.legal_to_play is True


def test_area_zero_8_bench_and_talonflame_excited_dive_and_fairy_zone() -> None:
    register_trainer_cards()
    dummy = registry.get("SVE-001")
    p1 = Player(Deck([dummy() for _ in range(60)]))
    p2 = Player(Deck([dummy() for _ in range(60)]))
    p1.id, p2.id = PlayerId.PLAYER1, PlayerId.PLAYER2

    # Mega Kangaskhan ex (Colorless Mega ex) Active + Tera Teal Mask Ogerpon ex + 5 more Bench = 6 Bench!
    kanga = registry.get("MEG-104")()
    kanga.position, kanga.cardPosition, kanga.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1
    p1.active = [kanga]

    bench_mons = [
        registry.get("TWM-025")(),  # Tera!
        registry.get("JTG-056")(),  # Lillie's Clefairy ex (Fairy Zone)
        registry.get("SSP-076")(),
        registry.get("SSP-111")(),
        registry.get("SSP-056")(),
        registry.get("TWM-064")(),
    ]
    for idx, m in enumerate(bench_mons, 1):
        m.position, m.cardPosition, m.index = PokemonPosition.BENCH, CardPosition.BENCH, idx
    p1.bench = bench_mons

    # Put Talonflame ex (Stage 2) in hand -> Excited Dive legal because Mega Kangaskhan ex is in play!
    talon = registry.get("DLR-088")()
    talon.cardPosition = CardPosition.HAND
    talon.index = 1
    p1.hand = [talon]

    opp_pult = registry.get("TWM-130")()  # Dragon-type Dragapult ex (320 HP)
    opp_pult.position, opp_pult.cardPosition, opp_pult.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1
    p2.active = [opp_pult]
    p2.bench = []

    state = State(p1, p2, rng=random.Random(7))
    state.turn = PlayerId.PLAYER1
    az = registry.get("SCR-131")()
    az.playedFrom = PlayerId.PLAYER1
    az.cardPosition = CardPosition.STADIUM
    state.stadium = [az]

    # StateChecker MUST allow 6 Benched Pokemon with Area Zero + Tera in play!
    StateChecker().check(state)
    assert p1.benchSize == 8

    # Excited Dive puts Stage 2 Talonflame ex directly onto Bench #7!
    acts = p1.get_actions(state)
    dive_act = next(a for a in acts if isinstance(a, UseAbilityAction) and a.ability.name == "Excited Dive")
    list(talon.reduce_action(dive_act, state))
    assert len(p1.bench) == 7
    StateChecker().check(state)

    # Discarding Area Zero forces p1 to discard 2 Benched Pokemon down to 5!
    _drive(az.reduce_action(DiscardStadiumAction(PlayerId.PLAYER1, az), state))
    assert p1.benchSize == 5
    assert len(p1.bench) == 5
    StateChecker().check(state)


def test_slowking_seek_inspiration_kyurem_trifrost_and_boomerang_energy() -> None:
    register_trainer_cards()
    dummy = registry.get("SVE-005")
    p1 = Player(Deck([dummy() for _ in range(60)]))
    p2 = Player(Deck([dummy() for _ in range(60)]))
    p1.id, p2.id = PlayerId.PLAYER1, PlayerId.PLAYER2

    king = registry.get("SCR-058")()
    p_e = registry.get("SVE-005")()
    boom = registry.get("TWM-166")()
    king.energy = [CardType.PSYCHIC, CardType.COLORLESS]
    king.attachment = [p_e, boom]
    king.position, king.cardPosition, king.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1
    p1.active = [king]

    # Put Kyurem (SFA 47) on top of p1's deck via Academy at Night setup
    kyu = registry.get("SFA-047")()
    kyu.cardPosition = CardPosition.LEFT
    kyu.index = 1
    p1.left = [kyu] + [dummy() for _ in range(10)]

    opp_a = registry.get("MEG-077")()  # 340 HP
    opp_b = registry.get("TWM-129")()  # 90 HP (KO'd by 110 Trifrost!)
    opp_a.position, opp_a.cardPosition, opp_a.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1
    opp_b.position, opp_b.cardPosition, opp_b.index = PokemonPosition.BENCH, CardPosition.BENCH, 1
    p2.active = [opp_a]
    p2.bench = [opp_b]
    for _ in range(3):
        pr = dummy()
        pr.cardPosition = CardPosition.PRIZE
        p1.prize.append(pr)

    state = State(p1, p2, rng=random.Random(9))
    state.turn = PlayerId.PLAYER1

    seek_act = next(a for a in king.get_actions(state) if a.attack.name == "Seek Inspiration")
    _drive(king.reduce_action(seek_act, state))

    # Kyurem discarded, Active took 110, Bench Drakloak KO'd, AND Boomerang Energy returned to Slowking!
    assert kyu in p1.discard
    assert opp_a.hp == 120  # Slowking (Psychic) hits Active Mega Lucario ex for 110 x2 Weakness = 220
    assert opp_b not in p2.bench
    assert any(c.name == "Drakloak" for c in p2.discard)
    assert boom in king.attachment
    assert king.energy == [CardType.COLORLESS]


def test_basic_box_vs_slowking_runs_full_games_and_web_launch() -> None:
    d_bb, _ = load_config_deck_lines("basic_box")
    d_sk, _ = load_config_deck_lines("slowking")

    a1 = BaselineAgent(level="strong", seed=51)
    a2 = BaselineAgent(level="strong", seed=52)
    sess = EngineSession(d_bb, d_sk, seed=505, mode="regular")
    steps = 0
    while not sess.done and steps < 250:
        actor = sess.acting_player
        agent = a1 if actor == PlayerId.PLAYER1 else a2
        idx = agent.select_action_index(sess.observe(actor), sess.last_info)
        sess.step_index(idx)
        steps += 1
    assert steps > 10

    st = api_new_match(
        NewMatchRequest(
            player_deck="basic_box",
            opp_deck="slowking",
            mode="coaching",
            ai_level="strong",
            seed=506,
        )
    )
    assert st["active"] is True
    assert st["match_score"]["deck1_name"] == "Basic Box (Mega Kangaskhan ex)"
    assert st["match_score"]["deck2_name"] == "Slowking (Seek Inspiration)"
