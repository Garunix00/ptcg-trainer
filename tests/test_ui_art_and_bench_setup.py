import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ptcg.core.enums import PlayerId
from src.engine_adapter.match_adapter import EngineSession, load_config_deck_lines
from src.web.app import ActionRequest, NewMatchRequest, api_match_action, api_new_match
from src.web.card_art import count_cached_images, reload_art_cache, resolve_card_image_url


def test_setup_allows_choosing_active_and_bench_pokemon() -> None:
    d1, _ = load_config_deck_lines("basic_box")
    d2, _ = load_config_deck_lines("mega_lucario_hariyama_las_vegas")

    # Find a seed where P1 opens with >= 2 Basics so Bench setup triggers
    chosen_seed = None
    for s in range(100, 140):
        sess = EngineSession(d1, d2, seed=s, mode="coaching")
        # Step 0: opening coin-flip winner chooses Go First / Go Second
        sess.step_index(0)
        if len(sess.available_actions) >= 2:
            chosen_seed = s
            break
    assert chosen_seed is not None

    sess = EngineSession(d1, d2, seed=chosen_seed, mode="coaching")
    # 0. Opening prompt is Turn-Order choice (Go First vs Go Second)
    assert sess.last_info.get("is_choosing_card") is True
    order_labels = [sess.describe_action(a) for a in sess.available_actions]
    assert any(lb.startswith("Go First") for lb in order_labels)
    assert any(lb.startswith("Go Second") for lb in order_labels)
    sess.step_index(0)

    # 1. Next prompt is Active setup (showing Going FIRST / Going SECOND)
    assert sess.last_info.get("is_choosing_card") is True
    assert "Active (Setup):" in sess.describe_action(sess.available_actions[0])
    tips_act = str(getattr(sess.last_info.get("prompt"), "tips", "") or "")
    assert "Going FIRST" in tips_act or "Going SECOND" in tips_act
    sess.step_index(0)

    # 2. Next prompt for P1 is Bench setup!
    assert sess.acting_player == PlayerId.PLAYER1
    assert "setup (bench" in str(getattr(sess.last_info.get("prompt"), "tips", "")).lower()
    labels = [sess.describe_action(a) for a in sess.available_actions]
    assert any(lb.startswith("Finish Bench Setup") for lb in labels)
    bench_idx = next(i for i, lb in enumerate(labels) if lb.startswith("Bench (Setup):"))

    # Place 1 Basic onto the Bench during setup
    sess.step_index(bench_idx)
    assert len(sess.env.gamestate.player1.active) == 1
    assert len(sess.env.gamestate.player1.bench) == 1
    assert sess.env.gamestate.player1.bench[0].firstTurnPlayed is True

    # If still in Bench setup, click Finish Bench Setup
    if (
        sess.acting_player == PlayerId.PLAYER1
        and "setup (bench" in str(getattr(sess.last_info.get("prompt"), "tips", "")).lower()
    ):
        fin_idx = next(
            i
            for i, a in enumerate(sess.available_actions)
            if sess.describe_action(a).startswith("Finish Bench Setup")
        )
        sess.step_index(fin_idx)

    assert len(sess.env.gamestate.player1.bench) == 1


def test_web_ui_setup_flow_and_stage4_card_art() -> None:
    reload_art_cache()
    assert count_cached_images() > 64

    # Stage 4 cards should now resolve to cached local images
    assert resolve_card_image_url("N's Zoroark ex", "JTG", "98") is not None
    assert resolve_card_image_url("Mega Kangaskhan ex", "MEG", "104") is not None
    assert resolve_card_image_url("Cynthia's Garchomp ex", "DRI", "104") is not None
    assert resolve_card_image_url("Crustle", "DRI", "12") is not None

    # Verify UI starts with pre-setup coin flip -> Active setup -> Bench setup cleanly
    st = api_new_match(
        NewMatchRequest(
            player_deck="basic_box",
            opp_deck="n_zoroark_ex",
            mode="coaching",
            ai_level="strong",
            seed=105,
        )
    )
    assert st["active"] is True
    assert st["last_coin_flip"] is not None
    if st.get("turn_order_choosing"):
        assert st["self"]["hand"] == []
        assert any(a["label"].startswith("Go First") for a in st["legal_actions"])
        st = api_match_action(ActionRequest(action_index=st["legal_actions"][0]["index"]))
    assert any(a["label"].startswith("Active (Setup):") for a in st["legal_actions"])
    # Pick Active
    st2 = api_match_action(ActionRequest(action_index=st["legal_actions"][0]["index"]))
    if st2["is_choosing_card"] and "setup (bench" in st2["prompt_tips"].lower():
        assert any(a["label"].startswith("Finish Bench Setup") for a in st2["legal_actions"])
