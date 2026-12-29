import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.web.app import ActionRequest, NewMatchRequest, api_match_action, api_new_match


def test_visual_card_picker_and_interactive_payload_on_setup_and_turn() -> None:
    st = api_new_match(
        NewMatchRequest(
            player_deck="basic_box",
            opp_deck="dragapult_ex_las_vegas",
            mode="coaching",
            ai_level="strong",
            seed=105,
        )
    )
    assert st["active"] is True
    assert st["self"]["bench_size"] == 5
    assert st["opponent"]["bench_size"] == 5

    # If human won the opening coin flip, pick Go First before Active setup
    if st.get("turn_order_choosing"):
        st = api_match_action(ActionRequest(action_index=st["legal_actions"][0]["index"]))

    # Opening Active setup should surface card_picker with card images!
    picker = st["card_picker"]
    assert picker is not None
    assert picker["min_select"] == 1 and picker["max_select"] == 1
    assert len(picker["cards"]) >= 1
    first_uid = picker["cards"][0]["uid"]
    act_idx = picker["combo_to_action"][first_uid]

    # Pick Active via visual picker combo map
    st2 = api_match_action(ActionRequest(action_index=act_idx))
    # Finish optional Bench setup if prompted
    while st2["is_choosing_card"] and st2["card_picker"] and st2["card_picker"]["zero_action_index"] is not None:
        st2 = api_match_action(ActionRequest(action_index=st2["card_picker"]["zero_action_index"]))

    # On your main turn, interactive map should exist with pass_turn & hand/active entries
    inter = st2["interactive"]
    assert inter is not None
    assert "hand" in inter and "active" in inter and "bench" in inter
    assert inter["pass_turn"] is not None
