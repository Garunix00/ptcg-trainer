import copy
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.engine_adapter.position_builder import BUILTIN_PRESETS
from src.web.app import (
    ActionRequest,
    EditorAnalyzeRequest,
    EditorPlayRequest,
    EditorSaveRequest,
    api_editor_analyze,
    api_editor_catalog,
    api_editor_load_position,
    api_editor_play,
    api_editor_save,
    api_match_action,
    api_match_undo,
    editor_page,
)


def test_editor_html_catalog_and_all_presets_pass_state_checker() -> None:
    html_ed = editor_page()
    assert "Real Board Position Editor" in html_ed
    assert "/static/editor.js" in html_ed

    cat = api_editor_catalog()
    assert len(cat["pokemon"]) >= 10
    assert len(cat["presets"]) == 3

    for pid, preset_spec in BUILTIN_PRESETS.items():
        res = api_editor_analyze(EditorAnalyzeRequest(spec=copy.deepcopy(preset_spec), hide_odds=False))
        assert res["valid"] is True, f"Preset {pid} failed validation"
        assert res["state_checker"] == "PASSED"
        assert res["legal_action_count"] >= 1
        assert res["coach"]["win_prob_pct"] is not None


def test_gravity_mountain_and_ko_last_turn_in_custom_position() -> None:
    spec = copy.deepcopy(BUILTIN_PRESETS["dragapult_gravity_munki_endgame"])
    res = api_editor_analyze(EditorAnalyzeRequest(spec=spec, hide_odds=False))

    # Dragapult ex under Gravity Mountain: 290 max HP, 30 damage -> 260/290 HP (NOT 260/320!)
    pult = res["board_preview"]["your_active"][0]
    assert pult["name"] == "Dragapult ex"
    assert pult["max_hp"] == 290
    assert pult["hp"] == 260
    assert pult["damage"] == 30

    # Fezandipiti ex Flip the Script should be legal because your_pokemon_ko_last_turn=True
    st = api_editor_play(EditorPlayRequest(spec=spec, mode="coaching", ai_level="strong", seed=505))
    assert any("Flip the Script" in a["label"] for a in st["legal_actions"])


def test_editor_rejects_invalid_positions_cleanly() -> None:
    bad_no_active = copy.deepcopy(BUILTIN_PRESETS["mega_lucario_lethal_puzzle"])
    bad_no_active["you"]["active"] = {}
    with pytest.raises(HTTPException) as exc1:
        api_editor_analyze(EditorAnalyzeRequest(spec=bad_no_active))
    assert exc1.value.status_code == 400

    bad_bench6 = copy.deepcopy(BUILTIN_PRESETS["mega_lucario_lethal_puzzle"])
    bad_bench6["you"]["bench"] = [{"name": "Riolu", "damage": 0, "energy": [], "tools": []} for _ in range(6)]
    with pytest.raises(HTTPException) as exc2:
        api_editor_analyze(EditorAnalyzeRequest(spec=bad_bench6))
    assert exc2.value.status_code == 400


def test_editor_save_reload_play_step_and_coaching_undo() -> None:
    spec = copy.deepcopy(BUILTIN_PRESETS["mega_lucario_lethal_puzzle"])
    spec["your_fighting_bonus"] = 30

    # Save & reload round-trip
    saved = api_editor_save(EditorSaveRequest(name="pytest_s3b2_puzzle", spec=spec))
    assert saved["saved"] is True
    loaded = api_editor_load_position("pytest_s3b2_puzzle")
    assert loaded["spec"]["your_fighting_bonus"] == 30

    # Launch live match from custom position
    st0 = api_editor_play(EditorPlayRequest(spec=loaded["spec"], mode="coaching", ai_level="strong", seed=888))
    assert st0["active"] is True
    assert st0["opponent"]["hand"] is None  # Strictly masked!
    assert st0["self"]["fighting_damage_bonus"] == 30
    assert st0["self"]["prize_count"] == 2
    assert st0["opponent"]["prize_count"] == 3

    # Step 1 action (attach Fighting Energy to Mega Lucario ex), then Undo back to exact custom state
    attach_act = next(a for a in st0["legal_actions"] if "attached [Fighting Energy] to [Mega Lucario ex]" in a["label"])
    st1 = api_match_action(ActionRequest(action_index=attach_act["index"], elapsed_seconds=3))
    assert len(st1["self"]["active"][0]["energy"]) == 2
    # Mega Brave should now preview 300 damage (+30 Premium Power Pro)!
    assert any("Mega Brave" in a["label"] and "for 300 damage" in a["label"] for a in st1["legal_actions"])

    st_undo = api_match_undo()
    assert len(st_undo["self"]["active"][0]["energy"]) == 1
    assert st_undo["self"]["prize_count"] == 2
