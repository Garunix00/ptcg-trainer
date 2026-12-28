import sys
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.cards.registry_bridge import build_coverage_report
from src.coach.prize_map import PokemonSlot, evaluate_board_denial
from src.engine_adapter.match_adapter import MatchClock, ReplaySession, prize_value_for_card


def test_prize_values_for_mega_ex() -> None:
    assert prize_value_for_card(is_mega_ex=True) == 3
    assert prize_value_for_card(is_ex=True) == 2
    assert prize_value_for_card() == 1


def test_forecast_format_blocks_tournament_play() -> None:
    fmt_forecast = ROOT / "config" / "formats" / "forecast_post_h_2027.json"
    rep = build_coverage_report("dragapult_ex_las_vegas", fmt_forecast)
    assert not rep.legal_to_play


def test_match_clock_2026_overtime_rules() -> None:
    clock = MatchClock()
    assert clock.remaining_seconds == 3000
    assert clock.overtime_remaining_seconds == 900

    # Hit time limit -> +3 extra turns and 15-minute overtime clock start
    clock.tick(player=1, seconds=3000)
    assert clock.time_called is True
    assert clock.extra_turns_remaining == 3
    assert clock.is_draw_by_time is False

    # Spending 15 minutes in overtime triggers draw by time
    clock.tick(player=2, seconds=900)
    assert clock.overtime_remaining_seconds == 0
    assert clock.is_draw_by_time is True

    # Separate clock: finishing all 3 extra turns triggers draw by time
    clock2 = MatchClock()
    clock2.tick(player=1, seconds=3000)
    clock2.end_overtime_turn()
    clock2.end_overtime_turn()
    assert clock2.is_draw_by_time is False
    clock2.end_overtime_turn()
    assert clock2.extra_turns_remaining == 0
    assert clock2.is_draw_by_time is True


def test_undo_restricted_to_coaching_mode() -> None:
    reg = ReplaySession(seed=1, deck1_id="mega_lucario", deck2_id="dragapult", mode="regular")
    reg.apply_action("Pass")
    with pytest.raises(PermissionError):
        reg.undo_last()

    coach = ReplaySession(seed=1, deck1_id="mega_lucario", deck2_id="dragapult", mode="coaching")
    coach.apply_action("Pass")
    assert coach.undo_last() == "Pass"


def test_prize_map_flags_lethal_3_prize_mega() -> None:
    pm = evaluate_board_denial(
        your_prizes_left=3,
        opp_prizes_left=3,
        your_board=[PokemonSlot("Mega Lucario ex", 340, 0, prizes=3, is_active=True)],
        opp_board=[PokemonSlot("Dragapult ex", 320, 0, prizes=2, is_active=True)],
    )
    assert pm["denial_warnings"]
