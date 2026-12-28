import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.web.app import (
    ActionRequest,
    NewMatchRequest,
    ToggleOddsRequest,
    api_match_action,
    api_match_coach,
    api_match_state,
    api_match_undo,
    api_meta,
    api_new_match,
    api_save_replay,
    api_toggle_odds,
    home,
    tools_page,
)


def test_web_ui_html_and_meta_endpoints() -> None:
    html_home = home()
    assert "PTCG Trainer" in html_home
    assert "/static/app.js" in html_home

    html_tools = tools_page()
    assert "Import TCG Live Decklist" in html_tools

    meta = api_meta()
    deck_keys = [d["key"] for d in meta["decks"]]
    assert "mega_lucario_hariyama_las_vegas" in deck_keys
    assert "dragapult_ex_las_vegas" in deck_keys


def test_coaching_mode_lifecycle_masked_obs_coach_undo_and_replay() -> None:
    st0 = api_new_match(
        NewMatchRequest(
            player_deck="mega_lucario_hariyama_las_vegas",
            opp_deck="dragapult_ex_las_vegas",
            mode="coaching",
            ai_level="strong",
            bo3=False,
            hide_odds=False,
            seed=2027,
        )
    )
    assert st0["active"] is True
    assert st0["mode"] == "coaching"
    assert st0["opponent"]["hand"] is None  # Strictly masked!
    assert len(st0["self"]["hand"]) == 7
    assert len(st0["legal_actions"]) >= 1
    assert st0["coach"] is not None
    assert st0["coach"]["odds_hidden"] is False

    # Pre-move Coach advice works in Coaching Mode
    advice_res = api_match_coach()
    assert "advice" in advice_res
    rec_idx = advice_res["advice"]["action_index"]

    # Step opening Active Pokemon selection (AI auto-runs its Turn 0 if it goes first)
    st1 = api_match_action(ActionRequest(action_index=rec_idx, elapsed_seconds=4))
    assert st1["opponent"]["hand"] is None
    assert len(st1["self"]["active"]) == 1
    assert len(st1["legal_actions"]) >= 1

    # Take one turn action and then Undo it back to the exact previous turn snapshot
    first_act_idx = st1["legal_actions"][0]["index"]
    _st2 = api_match_action(ActionRequest(action_index=first_act_idx, elapsed_seconds=5))
    st_undo = api_match_undo()
    assert st_undo["self"]["hand"] == st1["self"]["hand"]
    assert st_undo["self"]["active"] == st1["self"]["active"]

    # Toggle hide_odds live
    st_hidden = api_toggle_odds(ToggleOddsRequest(hide_odds=True))
    assert st_hidden["coach"]["odds_hidden"] is True
    assert st_hidden["coach"]["win_prob_pct"] is None

    # Save replay succeeds
    saved = api_save_replay()
    assert saved["filename"].endswith(".json")
    assert Path(saved["path"]).exists()


def test_regular_mode_blocks_coach_advice_and_undo() -> None:
    st = api_new_match(
        NewMatchRequest(
            player_deck="dragapult_ex_las_vegas",
            opp_deck="mega_lucario_hariyama_las_vegas",
            mode="regular",
            ai_level="strong",
            bo3=True,
            hide_odds=True,
            seed=3030,
        )
    )
    assert st["mode"] == "regular"
    assert st["coach"] is None
    assert st["bo3"] is True

    with pytest.raises(HTTPException) as exc_coach:
        api_match_coach()
    assert exc_coach.value.status_code == 403

    with pytest.raises(HTTPException) as exc_undo:
        api_match_undo()
    assert exc_undo.value.status_code == 403

    # State endpoint returns matching active match
    fetched = api_match_state()
    assert fetched["seed"] == st["seed"]
    assert fetched["opponent"]["hand"] is None


def test_ui_drakloak_disambiguation_gravity_mountain_hp_prizes_and_full_log() -> None:
    from ptcg.core.action import choose_card_actions
    from ptcg.core.card_registry import registry
    from ptcg.core.enums import CardPosition, CardType, PlayerId, PokemonPosition
    from src.cards.engine_cards.stage2_batch3 import apply_gravity_mountain_to_pokemon
    from src.web.app import match_manager

    api_new_match(
        NewMatchRequest(
            player_deck="dragapult_ex_las_vegas",
            opp_deck="mega_lucario_hariyama_las_vegas",
            mode="coaching",
            ai_level="strong",
            seed=2027,
        )
    )
    session = match_manager.session
    assert session is not None
    state = session.env.gamestate
    state.turn = PlayerId.PLAYER1
    state.turn_number = 4
    state.player1.firstTurn = False

    # 1. Gravity Mountain reduces Dragapult ex max_hp to 290 (0 damage, NOT 290/320 with -30 damage)
    pult = registry.get("TWM-130")()
    pult.position = PokemonPosition.ACTIVE
    pult.cardPosition = CardPosition.ACTIVE
    pult.index = 1
    gm = registry.get("SSP-177")()
    state.stadium = [gm]
    apply_gravity_mountain_to_pokemon(pult)
    state.player1.active = [pult]

    # 2. Two Benched Drakloaks -> must produce 2 distinct clickable Recon Directive buttons!
    d1 = registry.get("TWM-129")()
    d2 = registry.get("TWM-129")()
    d1.position = d2.position = PokemonPosition.BENCH
    d1.cardPosition = d2.cardPosition = CardPosition.BENCH
    d1.index, d2.index = 1, 2
    d1.energy = [CardType.FIRE]
    d1.attachment = [registry.get("SVE-002")()]
    state.player1.bench = [d1, d2]

    session.last_info = {
        "turn": PlayerId.PLAYER1,
        "raw_available_actions": state.player1.get_actions(state),
        "is_choosing_card": False,
        "prompt": None,
    }
    payload = match_manager.build_state_payload()

    pult_view = payload["self"]["active"][0]
    assert pult_view["hp"] == 290
    assert pult_view["max_hp"] == 290
    assert pult_view["damage"] == 0

    recon_btns = [a for a in payload["legal_actions"] if "Recon Directive" in a["label"]]
    assert len(recon_btns) == 2
    assert any("Bench #1" in b["label"] and "FIR" in b["label"] for b in recon_btns)
    assert any("Bench #2" in b["label"] for b in recon_btns)

    # 3. Taking 3 Prizes from 5 remaining collapses 10 combinations into 1 clean button
    from ptcg.core.reducer import reduce_choose_card_actions

    state.player1.prize = state.player1.prize[:5]
    prize_spec = choose_card_actions(
        PlayerId.PLAYER1,
        PlayerId.PLAYER1,
        3,
        3,
        state.player1.prize,
        hidden=True,
        tips="Congratulations! You may choose 3 prize card(s) and put them into your hand.",
    )
    _obs, _rew, _done, prize_info = next(reduce_choose_card_actions(prize_spec, state))
    assert len(prize_info["raw_available_actions"]) == 10
    session.last_info = prize_info
    prize_payload = match_manager.build_state_payload()
    assert len(prize_payload["legal_actions"]) == 1
    assert prize_payload["legal_actions"][0]["label"] == "Take 3 Prize Cards"

    # 4. Match log does NOT truncate at 40 entries
    match_manager.event_log = [{"actor": "SYS", "text": f"event {i}"} for i in range(65)]
    log_payload = match_manager.build_state_payload()
    assert len(log_payload["event_log"]) == 65
