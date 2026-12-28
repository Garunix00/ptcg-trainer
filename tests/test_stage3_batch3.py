import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.web.app import (
    ActionRequest,
    FormatDeckCheckRequest,
    FormatSelectRequest,
    NewMatchRequest,
    ReplayResumeRequest,
    ReplayStepRequest,
    api_check_deck_format,
    api_formats,
    api_list_replays,
    api_match_action,
    api_new_match,
    api_replay_resume,
    api_replay_step,
    api_save_replay,
    api_select_format,
    hub_page,
)


def test_format_switcher_and_post_h_rotation_legality() -> None:
    html_hub = hub_page()
    assert "Format Switcher" in html_hub
    assert "/static/hub.js" in html_hub

    fmts = api_formats()
    ids = [f["format_id"] for f in fmts["formats"]]
    assert "standard_2026_27" in ids
    assert "forecast_post_h_2027" in ids
    assert "unreleased_flowing_fists" in ids

    sample_text = (
        "3 Dragapult ex TWM 130\n"
        "3 Mega Lucario ex MEG 77\n"
        "1 Mega Lucario Z ex FF 58\n"
    )

    # Standard 2026-27 (H-I-J): Dragapult ex LEGAL, Mega Lucario ex LEGAL, Mega Lucario Z ex UNRELEASED
    res_std = api_check_deck_format(FormatDeckCheckRequest(format_id="standard_2026_27", deck_text=sample_text))
    by_name_std = {e["name"]: e for e in res_std["entries"]}
    assert by_name_std["Dragapult ex"]["catalog_status"] == "LEGAL"
    assert by_name_std["Mega Lucario ex"]["catalog_status"] == "LEGAL"
    assert by_name_std["Mega Lucario Z ex"]["catalog_status"] == "UNRELEASED"

    # Post-H Forecast (I-J): Dragapult ex (Mark H) rotates out, Mega Lucario ex (Mark I/J) stays LEGAL
    api_select_format(FormatSelectRequest(format_id="forecast_post_h_2027"))
    res_post_h = api_check_deck_format(FormatDeckCheckRequest(format_id="forecast_post_h_2027", deck_text=sample_text))
    by_name_ph = {e["name"]: e for e in res_post_h["entries"]}
    assert by_name_ph["Dragapult ex"]["catalog_status"].startswith("ROTATED")
    assert by_name_ph["Mega Lucario ex"]["catalog_status"] == "LEGAL"

    # Flowing Fists overlay: Mega Lucario Z ex shows PREVIEW (UNRELEASED)
    res_ff = api_check_deck_format(FormatDeckCheckRequest(format_id="unreleased_flowing_fists", deck_text=sample_text))
    by_name_ff = {e["name"]: e for e in res_ff["entries"]}
    assert by_name_ff["Mega Lucario Z ex"]["catalog_status"] == "PREVIEW (UNRELEASED)"

    # Reset active format back to official Standard 2026-27
    api_select_format(FormatSelectRequest(format_id="standard_2026_27"))


def test_replay_hub_step_inspector_and_resume_live_match() -> None:
    st0 = api_new_match(
        NewMatchRequest(
            player_deck="mega_lucario_hariyama_las_vegas",
            opp_deck="dragapult_ex_las_vegas",
            mode="coaching",
            ai_level="strong",
            seed=4242,
        )
    )
    # Pick opening Active Pokemon + 1 turn action, then save replay
    st1 = api_match_action(ActionRequest(action_index=st0["legal_actions"][0]["index"], elapsed_seconds=3))
    api_match_action(ActionRequest(action_index=st1["legal_actions"][0]["index"], elapsed_seconds=3))
    saved = api_save_replay()
    fname = saved["filename"]

    # Replay appears in list
    replays = api_list_replays()["replays"]
    assert any(r["filename"] == fname for r in replays)

    # Step inspector deterministically reconstructs step 1 and final step
    step1 = api_replay_step(ReplayStepRequest(filename=fname, step_index=1))
    assert step1["step_index"] == 1
    assert step1["total_steps"] >= 2

    # Resume live match from step 1
    resumed = api_replay_resume(ReplayResumeRequest(filename=fname, step_index=1, mode="coaching", ai_level="strong"))
    assert resumed["active"] is True
    assert resumed["opponent"]["hand"] is None
    assert len(resumed["legal_actions"]) >= 1
