import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ptcg.core.action import AttackAction, DiscardStadiumAction, PutStadiumAction, UseAbilityAction, UseItemAction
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


def test_batch4_decks_100_percent_verified_in_engine() -> None:
    register_trainer_cards()
    fmt = ROOT / "config" / "formats" / "standard_2026_27.json"
    deck_file = ROOT / "config" / "decks" / "stage4_batch4.json"

    for dk in ("dragapult_dusknoir", "dragapult_blaziken", "mega_rayquaza_ex"):
        rep = build_coverage_report(dk, format_path=fmt, deck_file=deck_file)
        assert rep.total_cards == 60, f"{dk} count != 60"
        assert rep.todo_entries == [], f"{dk} missing: {rep.todo_entries}"
        assert rep.unverified_engine_entries == [], f"{dk} unverified: {rep.unverified_engine_entries}"
        assert rep.legal_to_play is True


def test_rare_candy_blaziken_patrat_watchful_eye_and_iron_thorns_lock() -> None:
    register_trainer_cards()
    dummy = registry.get("SVE-002")
    p1 = Player(Deck([dummy() for _ in range(60)]))
    p2 = Player(Deck([dummy() for _ in range(60)]))
    p1.id, p2.id = PlayerId.PLAYER1, PlayerId.PLAYER2
    p1.firstTurn = False

    # Torchic (played last turn) + Rare Candy + Blaziken ex in hand
    torchic = registry.get("DRI-040")()
    torchic.position, torchic.cardPosition, torchic.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1
    torchic.firstTurnPlayed = False
    munki = registry.get("TWM-095")()
    munki.energy = [CardType.DARK]
    munki.attachment = [registry.get("SVE-007")()]
    munki.hp = 80  # 30 damage on Munkidori
    munki.position, munki.cardPosition, munki.index = PokemonPosition.BENCH, CardPosition.BENCH, 1

    candy = registry.get("MEG-125")()
    blaze = registry.get("JTG-024")()
    candy.cardPosition, candy.index = CardPosition.HAND, 1
    blaze.cardPosition, blaze.index = CardPosition.HAND, 2

    # P2 has Patrat (blocks Adrena-Brain!) and Iron Thorns ex Active (blocks Rule Box ex Abilities)
    thorns = registry.get("TWM-077")()
    thorns.position, thorns.cardPosition, thorns.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1
    patrat = registry.get("CRI-070")()
    patrat.position, patrat.cardPosition, patrat.index = PokemonPosition.BENCH, CardPosition.BENCH, 1

    p1.active = [torchic]
    p1.bench = [munki]
    p1.hand = [candy, blaze]
    p1.discard = [dummy()]
    p2.active = [thorns]
    p2.bench = [patrat]

    state = State(p1, p2, rng=random.Random(14))
    state.turn = PlayerId.PLAYER1

    # 1. Patrat's Watchful Eye blocks Munkidori's Adrena-Brain
    acts = p1.get_actions(state)
    assert not any(isinstance(a, UseAbilityAction) and a.ability.name == "Adrena-Brain" for a in acts)

    # 2. Rare Candy evolves Torchic directly into Blaziken ex!
    rc_act = next(a for a in acts if isinstance(a, UseItemAction) and a.source is candy)
    _drive(candy.reduce_action(rc_act, state))
    assert p1.active[0].name == "Blaziken ex"

    # 3. Iron Thorns ex Active suppresses Blaziken ex's Seething Spirit (Rule Box non-Future)
    acts2 = p1.get_actions(state)
    assert not any(isinstance(a, UseAbilityAction) and a.ability.name == "Seething Spirit" for a in acts2)


def test_legendary_pyroduct_combined_stadium_and_mega_rayquaza_storm_emerald() -> None:
    register_trainer_cards()
    f_e = registry.get("SVE-002")
    l_e = registry.get("SVE-004")
    p1 = Player(Deck([f_e() for _ in range(60)]))
    p2 = Player(Deck([f_e() for _ in range(60)]))
    p1.id, p2.id = PlayerId.PLAYER1, PlayerId.PLAYER2
    p1.firstTurn = False

    ray = registry.get("DLR-084")()
    ray.energy = [CardType.FIRE, CardType.LIGHTNING, CardType.FIRE]
    ray.attachment = [f_e(), l_e(), f_e()]
    ray.position, ray.cardPosition, ray.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1
    hooh = registry.get("DRI-039")()
    hooh.energy = [CardType.FIRE, CardType.LIGHTNING]
    hooh.attachment = [f_e(), l_e()]
    hooh.position, hooh.cardPosition, hooh.index = PokemonPosition.BENCH, CardPosition.BENCH, 1

    left_half = registry.get("DLR-094")()
    right_half = registry.get("DLR-095")()
    left_half.cardPosition, left_half.index = CardPosition.HAND, 1
    right_half.cardPosition, right_half.index = CardPosition.HAND, 2

    # P2 has Crustle (Stage 1, immune to ex ONLY when Evolution abilities aren't suppressed!)
    crustle = registry.get("DRI-012")()
    crustle.position, crustle.cardPosition, crustle.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1
    p1.active = [ray]
    p1.bench = [hooh]
    p1.hand = [left_half]  # Only 1 half -> cannot play yet!
    p2.active = [crustle]
    p2.bench = [registry.get("MEG-077")()]
    p2.bench[0].position, p2.bench[0].cardPosition, p2.bench[0].index = PokemonPosition.BENCH, CardPosition.BENCH, 1
    for idx in range(1, 4):
        pr = f_e()
        pr.cardPosition, pr.index = CardPosition.PRIZE, idx
        p1.prize.append(pr)

    state = State(p1, p2, rng=random.Random(15))
    state.turn = PlayerId.PLAYER1

    # Single half alone CANNOT be played
    assert not any(isinstance(a, PutStadiumAction) for a in p1.get_actions(state))

    # Add Right Half -> now playable, consumes BOTH halves from hand, and passes StateChecker!
    p1.hand.append(right_half)
    put_act = next(a for a in p1.get_actions(state) if isinstance(a, PutStadiumAction))
    list(left_half.reduce_action(put_act, state))
    assert len(p1.hand) == 0
    assert len(state.stadium) == 1
    StateChecker().check(state)

    # Storm Emerald: 5 Fire/Lightning Energy on board = 250 damage, pierces Crustle because Pyroduct shuts off Mysterious Rock Inn!
    atk_act = next(a for a in ray.get_actions(state) if isinstance(a, AttackAction))
    _drive(ray.reduce_action(atk_act, state))
    assert crustle not in p2.active

    # Discarding Legendary Pyroduct puts BOTH halves into p1.discard
    list(left_half.reduce_action(DiscardStadiumAction(PlayerId.PLAYER1, left_half), state))
    assert len(state.stadium) == 0
    assert {"DLR-094", "DLR-095"}.issubset({c.id for c in p1.discard})


def test_batch4_matchups_run_clean_full_games_and_web_launch() -> None:
    d_dd, _ = load_config_deck_lines("dragapult_dusknoir")
    d_db, _ = load_config_deck_lines("dragapult_blaziken")
    d_ray, _ = load_config_deck_lines("mega_rayquaza_ex")
    d_exca, _ = load_config_deck_lines("mega_excadrill_ex")

    for name, d1, d2, seed in [
        ("dusknoir_vs_rayquaza", d_dd, d_ray, 701),
        ("blaziken_vs_excadrill", d_db, d_exca, 702),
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
            player_deck="mega_rayquaza_ex",
            opp_deck="dragapult_dusknoir",
            mode="coaching",
            ai_level="strong",
            seed=703,
        )
    )
    assert st["active"] is True
    assert st["match_score"]["deck1_name"] == "Mega Rayquaza ex (Legendary Pyroduct)"
    assert st["match_score"]["deck2_name"] == "Dragapult Dusknoir (Cursed Blast)"
