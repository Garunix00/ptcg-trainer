import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ptcg.core.action import AttachEnergyAction, AttackAction, UseAbilityAction, UseSupporterAction, UseToolAction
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
from src.web.session_manager import PLAYABLE_DECKS


def _drive(gen):
    step = next(gen)
    while True:
        _obs, _r, _done, info = step
        avail = info["raw_available_actions"]
        pick = next((a for a in avail if getattr(a, "chosen", [])), avail[0])
        try:
            step = gen.send(pick)
        except StopIteration:
            break


def test_batch7_and_all_21_roster_decks_100_percent_verified() -> None:
    register_trainer_cards()
    fmt = ROOT / "config" / "formats" / "standard_2026_27.json"
    deck_file = ROOT / "config" / "decks" / "stage4_batch7.json"

    for dk in ("cynthias_garchomp_ex", "ethans_typhlosion", "mega_venusaur_ex", "mega_starmie_ex"):
        rep = build_coverage_report(dk, format_path=fmt, deck_file=deck_file)
        assert rep.total_cards == 60, f"{dk} count != 60"
        assert rep.todo_entries == [], f"{dk} missing: {rep.todo_entries}"
        assert rep.unverified_engine_entries == [], f"{dk} unverified: {rep.unverified_engine_entries}"
        assert rep.legal_to_play is True

    # Confirm all 21 archetypes are registered & load cleanly as 60-card decks!
    assert len(PLAYABLE_DECKS) == 21
    for dk in PLAYABLE_DECKS:
        lines, counts = load_config_deck_lines(dk)
        assert sum(counts.values()) == 60, f"{dk} total != 60"
        assert len(lines) >= 10


def test_cynthia_roserade_power_weight_neo_upper_and_psyduck_damp() -> None:
    register_trainer_cards()
    f_e = registry.get("SVE-006")
    p1 = Player(Deck([f_e() for _ in range(60)]))
    p2 = Player(Deck([f_e() for _ in range(60)]))
    p1.id, p2.id = PlayerId.PLAYER1, PlayerId.PLAYER2
    p1.firstTurn = False

    # Cynthia's Garchomp ex (Stage 2, 330 HP) + Cynthia's Power Weight (+70 HP -> 400) + Roserade (+30) + Neo Upper ({ANY}{ANY})
    gar = registry.get("DRI-104")()
    gar.position, gar.cardPosition, gar.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1
    rose = registry.get("DRI-008")()
    rose.position, rose.cardPosition, rose.index = PokemonPosition.BENCH, CardPosition.BENCH, 1
    psy = registry.get("ASC-039")()
    psy.position, psy.cardPosition, psy.index = PokemonPosition.BENCH, CardPosition.BENCH, 2

    weight = registry.get("DRI-162")()
    weight.cardPosition, weight.index = CardPosition.HAND, 1
    neo = registry.get("TEF-162")()
    neo.cardPosition, neo.index = CardPosition.HAND, 2

    # P2 has Mega Venusaur ex (380 HP) Active + Dusknoir on Bench (blocked by Psyduck Damp!)
    venu = registry.get("MEG-003")()
    venu.position, venu.cardPosition, venu.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1
    noir = registry.get("PRE-037")()
    noir.position, noir.cardPosition, noir.index = PokemonPosition.BENCH, CardPosition.BENCH, 1

    p1.active = [gar]
    p1.bench = [rose, psy]
    p1.hand = [weight, neo]
    p1.left = [f_e() for _ in range(10)]
    p2.active = [venu]
    p2.bench = [noir]
    p2.left = [f_e() for _ in range(10)]
    for pl in (p1, p2):
        for idx, c in enumerate(pl.left, 1):
            c.cardPosition, c.index = CardPosition.LEFT, idx

    state = State(p1, p2, rng=random.Random(41))
    state.turn = PlayerId.PLAYER1

    # 1. Attach Cynthia's Power Weight -> 400 HP!
    weight.reduce_action(UseToolAction(PlayerId.PLAYER1, weight, gar), state)
    assert gar.max_hp == 400 and gar.hp == 400

    # 2. Attach Neo Upper Energy to Stage 2 Garchomp ex -> provides {ANY}{ANY} (pays [F][F] for Draconic Buster!)
    neo.reduce_action(AttachEnergyAction(PlayerId.PLAYER1, neo, gar), state)
    assert gar.energy == [CardType.ANY, CardType.ANY]
    StateChecker().check(state)

    # 3. Draconic Buster hits 260 + 30 (Roserade) = 290 damage -> Mega Venusaur ex drops 380 -> 90!
    db_act = next(a for a in gar.get_actions(state) if a.attack.name == "Draconic Buster")
    list(gar.reduce_action(db_act, state))
    assert venu.hp == 90

    # 4. Now P2's turn: Psyduck's Damp MUST block Dusknoir's Cursed Blast!
    p2_acts = p2.get_actions(state)
    assert not any(isinstance(a, UseAbilityAction) and a.ability.name == "Cursed Blast" for a in p2_acts)


def test_salvatore_turn1_mega_starmie_and_ethans_typhlosion_victini() -> None:
    register_trainer_cards()
    w_e = registry.get("SVE-003")
    p1 = Player(Deck([w_e() for _ in range(60)]))
    p2 = Player(Deck([w_e() for _ in range(60)]))
    p1.id, p2.id = PlayerId.PLAYER1, PlayerId.PLAYER2
    p1.firstTurn = True  # Going second Turn 1!
    p1.supporterPlayedTurn = False

    staryu = registry.get("POR-020")()
    staryu.position, staryu.cardPosition, staryu.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1
    staryu.firstTurnPlayed = True
    salv = registry.get("TEF-160")()
    salv.cardPosition, salv.index = CardPosition.HAND, 1
    starmie = registry.get("POR-021")()
    starmie.cardPosition, starmie.index = CardPosition.LEFT, 1

    p1.active = [staryu]
    p1.hand = [salv]
    p1.left = [starmie] + [w_e() for _ in range(8)]

    typh = registry.get("DRI-034")()
    typh.energy = [CardType.FIRE]
    typh.attachment = [registry.get("SVE-002")()]
    typh.position, typh.cardPosition, typh.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1
    vic = registry.get("SSP-021")()
    vic.position, vic.cardPosition, vic.index = PokemonPosition.BENCH, CardPosition.BENCH, 1
    p2.active = [typh]
    p2.bench = [vic]
    p2.discard = [registry.get("DRI-165")(), registry.get("DRI-165")(), registry.get("DRI-165")()]
    p2.left = [w_e() for _ in range(10)]

    state = State(p1, p2, rng=random.Random(42))
    state.turn = PlayerId.PLAYER1
    state.turn_number = 1

    # 1. Salvatore evolves Staryu -> Mega Starmie ex on the same turn it was played!
    salv_act = next(a for a in p1.get_actions(state) if isinstance(a, UseSupporterAction) and a.source is salv)
    _drive(salv.reduce_action(salv_act, state))
    assert p1.active[0].name == "Mega Starmie ex"

    # 2. Ethan's Typhlosion Buddy Blast with 3 Ethan's Adventure in discard + Victini (+10) = 40 + 180 + 10 = 230!
    state.turn = PlayerId.PLAYER2
    p2.firstTurn = False
    bb_act = next(a for a in typh.get_actions(state) if a.attack.name == "Buddy Blast")
    list(typh.reduce_action(bb_act, state))
    assert p1.active[0].hp == 100  # 330 - 230 = 100


def test_batch7_matchups_run_clean_full_games_and_web_launch() -> None:
    d_gar, _ = load_config_deck_lines("cynthias_garchomp_ex")
    d_typ, _ = load_config_deck_lines("ethans_typhlosion")
    d_ven, _ = load_config_deck_lines("mega_venusaur_ex")
    d_sta, _ = load_config_deck_lines("mega_starmie_ex")

    for name, d1, d2, seed in [
        ("garchomp_vs_typhlosion", d_gar, d_typ, 1001),
        ("venusaur_vs_starmie", d_ven, d_sta, 1002),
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
            player_deck="cynthias_garchomp_ex",
            opp_deck="mega_starmie_ex",
            mode="coaching",
            ai_level="strong",
            seed=1003,
        )
    )
    assert st["active"] is True
    assert st["match_score"]["deck1_name"] == "Cynthia's Garchomp ex (Roserade)"
    assert st["match_score"]["deck2_name"] == "Mega Starmie ex (Salvatore / Mega Froslass)"
