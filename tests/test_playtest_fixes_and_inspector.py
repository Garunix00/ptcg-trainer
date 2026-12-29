import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import ptcg.utils.utils as ptcg_utils
from ptcg.core.action import AttackAction, RetreatAction, UseAbilityAction
from ptcg.core.card_registry import registry
from ptcg.core.deck import Deck
from ptcg.core.enums import CardPosition, CardType, PlayerId, PokemonPosition
from ptcg.core.player import Player
from ptcg.core.state import State

from src.cards.plugin_loader import register_trainer_cards
from src.web.app import api_card_info


def _drive(gen):
    step = next(gen)
    while True:
        _obs, _r, _done, info = step
        avail = info["raw_available_actions"]
        try:
            step = gen.send(avail[0])
        except StopIteration:
            break


def test_sob_and_clutch_lock_retreat_but_allow_switching() -> None:
    register_trainer_cards()
    d_e = registry.get("SVE-007")
    p1 = Player(Deck([d_e() for _ in range(60)]))
    p2 = Player(Deck([d_e() for _ in range(60)]))
    p1.id, p2.id = PlayerId.PLAYER1, PlayerId.PLAYER2
    p1.firstTurn = False
    p2.firstTurn = False

    # P1 has Wellspring Mask Ogerpon ex (Sob)
    well = registry.get("TWM-064")()
    well.energy = [CardType.WATER]
    well.attachment = [registry.get("SVE-003")()]
    well.position, well.cardPosition, well.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1

    # P2 has Munkidori Active (1 Energy -> can normally retreat) + Bench Zoroark + Pecharunt ex
    munki = registry.get("TWM-095")()
    munki.energy = [CardType.DARK]
    munki.attachment = [d_e()]
    munki.position, munki.cardPosition, munki.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1
    zoro = registry.get("JTG-098")()
    zoro.position, zoro.cardPosition, zoro.index = PokemonPosition.BENCH, CardPosition.BENCH, 1
    pech = registry.get("SFA-039")()
    pech.position, pech.cardPosition, pech.index = PokemonPosition.BENCH, CardPosition.BENCH, 2

    p1.active = [well]
    p2.active = [munki]
    p2.bench = [zoro, pech]
    for pl in (p1, p2):
        pl.left = [d_e() for _ in range(10)]
        for i, c in enumerate(pl.left, 1):
            c.cardPosition, c.index = CardPosition.LEFT, i
        pl.prize = [d_e() for _ in range(6)]
        for i, c in enumerate(pl.prize, 1):
            c.cardPosition, c.index = CardPosition.PRIZE, i

    state = State(p1, p2, rng=random.Random(51))
    state.turn = PlayerId.PLAYER1
    state.turn_number = 2

    # 1. Wellspring uses Sob on Munkidori -> ends P1 turn (now P2 turn_number == 3)
    sob_act = next(a for a in well.get_actions(state) if a.attack.name == "Sob")
    list(well.reduce_action(sob_act, state))
    assert state.turn == PlayerId.PLAYER2
    assert munki.hp == 90

    # 2. On P2's turn, Munkidori MUST NOT have a RetreatAction!
    p2_acts = p2.get_actions(state)
    assert not any(isinstance(a, RetreatAction) for a in p2_acts)

    # 3. Switching via Pecharunt ex Subjugating Chains STILL works & clears the lock on Munkidori!
    sc_act = next(a for a in p2_acts if isinstance(a, UseAbilityAction) and a.ability.name == "Subjugating Chains")
    _drive(pech.reduce_action(sc_act, state))
    assert p2.active[0] is zoro
    assert getattr(munki, "_retreat_locked_turn", None) is None

    # 4. Also verify Yveltal's Clutch locks retreat!
    yvel = registry.get("MEG-088")()
    yvel.energy = [CardType.DARK]
    yvel.attachment = [d_e()]
    yvel.position, yvel.cardPosition, yvel.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1
    p1.active = [yvel]
    zoro.energy = [CardType.DARK, CardType.DARK]
    zoro.attachment = [d_e(), d_e()]
    state.turn = PlayerId.PLAYER1
    clutch_act = next(a for a in yvel.get_actions(state) if a.attack.name == "Clutch")
    list(yvel.reduce_action(clutch_act, state))
    assert state.turn == PlayerId.PLAYER2
    assert not any(isinstance(a, RetreatAction) for a in p2.get_actions(state))


def test_pecharunt_poison_checkup_and_binding_mochi_on_night_joker() -> None:
    register_trainer_cards()
    d_e = registry.get("SVE-007")
    p1 = Player(Deck([d_e() for _ in range(60)]))
    p2 = Player(Deck([d_e() for _ in range(60)]))
    p1.id, p2.id = PlayerId.PLAYER1, PlayerId.PLAYER2
    p1.firstTurn = False
    p2.firstTurn = False

    # P1 has Pecharunt ex Active, N's Zoroark ex (with Binding Mochi + 2 Dark Energy) + N's Zekrom on Bench
    pech = registry.get("SFA-039")()
    pech.position, pech.cardPosition, pech.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1

    zoro = registry.get("JTG-098")()
    mochi = registry.get("PRE-095")()
    mochi.hasAttached = True
    mochi.attachedTo = [zoro]
    mochi.cardPosition, mochi.index = CardPosition.BENCH_ATTACHMENT, 1
    zoro.energy = [CardType.DARK, CardType.DARK]
    zoro.attachment = [d_e(), d_e(), mochi]
    zoro.position, zoro.cardPosition, zoro.index = PokemonPosition.BENCH, CardPosition.BENCH, 1

    zek_id = next(cid for cid, m in registry._meta.items() if m.name == "N's Zekrom")
    zek = registry.get(zek_id)()
    zek.position, zek.cardPosition, zek.index = PokemonPosition.BENCH, CardPosition.BENCH, 2

    # P2 has 340 HP Mega Lucario ex Active (so 250 vs 290 is unambiguous!)
    luc = registry.get("MEG-077")()
    luc.position, luc.cardPosition, luc.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1

    p1.active = [pech]
    p1.bench = [zoro, zek]
    p2.active = [luc]
    for pl in (p1, p2):
        pl.left = [d_e() for _ in range(10)]
        for i, c in enumerate(pl.left, 1):
            c.cardPosition, c.index = CardPosition.LEFT, i
        pl.prize = [d_e() for _ in range(6)]
        for i, c in enumerate(pl.prize, 1):
            c.cardPosition, c.index = CardPosition.PRIZE, i

    state = State(p1, p2, rng=random.Random(52))
    state.turn = PlayerId.PLAYER1
    state.turn_number = 2

    # 1. Subjugating Chains brings N's Zoroark ex to Active & Poisons it
    sc_act = next(a for a in p1.get_actions(state) if isinstance(a, UseAbilityAction) and a.ability.name == "Subjugating Chains")
    _drive(pech.reduce_action(sc_act, state))
    assert p1.active[0] is zoro
    assert getattr(zoro, "_is_poisoned", False) is True

    # 2. Night Joker copies N's Zekrom Rampaging Thunder (250) + Binding Mochi (+40) = 290 dmg!
    nj_act = next(a for a in zoro.get_actions(state) if isinstance(a, AttackAction) and a.attack.name == "Night Joker")
    # Pick Rampaging Thunder option
    gen = zoro.reduce_action(nj_act, state)
    step = next(gen)
    avail = step[3]["raw_available_actions"]
    rt_pick = next(a for a in avail if "Rampaging Thunder" in a.chosen[0].name)
    try:
        gen.send(rt_pick)
    except StopIteration:
        pass

    assert luc.hp == 50  # 340 - (250 + 40 Binding Mochi) = 50 HP!
    # 3. End-of-turn Pokemon Checkup ALSO dealt 10 Poison damage to N's Zoroark ex (280 -> 270)!
    assert zoro.hp == 270

    # 4. End P2's turn -> another Checkup deals 10 more Poison damage (270 -> 260)!
    ptcg_utils.next_turn(state)
    assert zoro.hp == 260


def test_card_inspector_api_returns_full_details() -> None:
    info = api_card_info(name="N's Zoroark ex", set_code="JTG", number="98")
    assert info["found"] is True
    assert info["hp"] == 280
    assert any(a["name"] == "Trade" for a in info["abilities"])
    assert any(a["name"] == "Night Joker" for a in info["attacks"])

    mochi_info = api_card_info(name="Binding Mochi", set_code="PRE", number="95")
    assert mochi_info["found"] is True
    assert "40 more damage" in mochi_info["text"]
