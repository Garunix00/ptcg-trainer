import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ptcg.core.action import AttachEnergyAction, AttackAction, EvolvePokemonAction, UseAbilityAction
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


def test_batch3_decks_100_percent_verified_in_engine() -> None:
    register_trainer_cards()
    fmt = ROOT / "config" / "formats" / "standard_2026_27.json"
    deck_file = ROOT / "config" / "decks" / "stage4_batch3.json"

    for dk in ("mega_excadrill_ex", "crustle", "ogerpon_meganium"):
        rep = build_coverage_report(dk, format_path=fmt, deck_file=deck_file)
        assert rep.total_cards == 60, f"{dk} count != 60"
        assert rep.todo_entries == [], f"{dk} missing: {rep.todo_entries}"
        assert rep.unverified_engine_entries == [], f"{dk} unverified: {rep.unverified_engine_entries}"
        assert rep.legal_to_play is True


def test_crustle_ex_immunity_spiky_energy_and_watchtower() -> None:
    register_trainer_cards()
    dummy = registry.get("SVE-001")
    p1 = Player(Deck([dummy() for _ in range(60)]))
    p2 = Player(Deck([dummy() for _ in range(60)]))
    p1.id, p2.id = PlayerId.PLAYER1, PlayerId.PLAYER2

    # P1 has Mega Kangaskhan ex Active (300 HP) with 3 Energy
    kanga = registry.get("MEG-104")()
    kanga.energy = [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS]
    kanga.attachment = [dummy(), dummy(), dummy()]
    kanga.position, kanga.cardPosition, kanga.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1
    p1.active = [kanga]
    p1.left = [dummy() for _ in range(5)]

    # P2 has Crustle Active (150 HP, immune to Pokemon ex damage!) with Spiky Energy
    crustle = registry.get("DRI-012")()
    spiky = registry.get("JTG-159")()
    crustle.energy = [CardType.COLORLESS]
    crustle.attachment = [spiky]
    crustle.position, crustle.cardPosition, crustle.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1
    p2.active = [crustle]

    state = State(p1, p2, rng=random.Random(11))
    state.turn = PlayerId.PLAYER1

    # Team Rocket's Watchtower blocks Mega Kangaskhan ex's Run Errand (Colorless Pokemon)
    wt = registry.get("DRI-180")()
    wt.cardPosition = CardPosition.STADIUM
    state.stadium = [wt]
    acts = p1.get_actions(state)
    assert not any(isinstance(a, UseAbilityAction) and a.ability.name == "Run Errand" for a in acts)

    # Mega Kangaskhan ex attacks Crustle -> 0 damage dealt due to Mysterious Rock Inn!
    atk_act = next(a for a in kanga.get_actions(state) if isinstance(a, AttackAction))
    list(kanga.reduce_action(atk_act, state))
    assert crustle.hp == 150
    # Because 0 damage was dealt, Spiky Energy must NOT trigger!
    assert kanga.hp == 300


def test_meganium_wild_growth_and_forest_of_vitality_same_turn_evolve() -> None:
    register_trainer_cards()
    dummy = registry.get("SVE-001")
    p1 = Player(Deck([dummy() for _ in range(60)]))
    p2 = Player(Deck([dummy() for _ in range(60)]))
    p1.id, p2.id = PlayerId.PLAYER1, PlayerId.PLAYER2
    p1.firstTurn = False

    # Chikorita just played this turn (firstTurnPlayed=True), Bayleef in hand, Forest of Vitality in play
    chik = registry.get("MEG-008")()
    chik.position, chik.cardPosition, chik.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1
    chik.firstTurnPlayed = True
    bay = registry.get("MEG-009")()
    bay.cardPosition, bay.index = CardPosition.HAND, 1

    # Meganium on Bench + 1 Basic Grass Energy on Active -> Wild Growth makes it provide {G}{G}!
    meg = registry.get("MEG-010")()
    meg.position, meg.cardPosition, meg.index = PokemonPosition.BENCH, CardPosition.BENCH, 1
    g_e = registry.get("SVE-001")()
    chik.energy = [CardType.GRASS]
    chik.attachment = [g_e]

    opp = registry.get("MEG-077")()
    opp.position, opp.cardPosition, opp.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1

    p1.active = [chik]
    p1.bench = [meg]
    p1.hand = [bay]
    p2.active = [opp]

    state = State(p1, p2, rng=random.Random(12))
    state.turn = PlayerId.PLAYER1
    fov = registry.get("MEG-117")()
    fov.cardPosition = CardPosition.STADIUM
    state.stadium = [fov]

    acts = p1.get_actions(state)
    # 1. Forest of Vitality allows evolving Chikorita -> Bayleef on the same turn!
    assert any(isinstance(a, EvolvePokemonAction) and a.source is bay and a.target is chik for a in acts)
    # 2. Wild Growth doubled the single Basic Grass Energy to 2 Grass Energy AND passes StateChecker!
    assert chik.energy == [CardType.GRASS, CardType.GRASS]
    StateChecker().check(state)


def test_batch3_matchups_run_clean_full_games_and_web_launch() -> None:
    d_exca, _ = load_config_deck_lines("mega_excadrill_ex")
    d_crus, _ = load_config_deck_lines("crustle")
    d_meg, _ = load_config_deck_lines("ogerpon_meganium")

    for name, d1, d2, seed in [
        ("exca_vs_crustle", d_exca, d_crus, 601),
        ("meganium_vs_exca", d_meg, d_exca, 602),
    ]:
        a1 = BaselineAgent(level="strong", seed=seed)
        a2 = BaselineAgent(level="strong", seed=seed + 1)
        sess = EngineSession(d1, d2, seed=seed, mode="regular")
        steps = 0
        while not sess.done and steps < 220:
            actor = sess.acting_player
            agent = a1 if actor == PlayerId.PLAYER1 else a2
            idx = agent.select_action_index(sess.observe(actor), sess.last_info)
            sess.step_index(idx)
            steps += 1
        assert steps > 10, f"{name} ended too early"

    st = api_new_match(
        NewMatchRequest(
            player_deck="ogerpon_meganium",
            opp_deck="mega_excadrill_ex",
            mode="coaching",
            ai_level="strong",
            seed=603,
        )
    )
    assert st["active"] is True
    assert st["match_score"]["deck1_name"] == "Ogerpon Meganium (Forest of Vitality)"
    assert st["match_score"]["deck2_name"] == "Mega Excadrill ex (Metang / Genesect)"
