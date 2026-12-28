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
