import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.cards.registry_bridge import build_coverage_report
from src.coach.prize_map import PokemonSlot, evaluate_board_denial
from src.engine_adapter.match_adapter import ReplaySession, prize_value_for_card


def main() -> None:
    fmt_official = ROOT / "config" / "formats" / "standard_2026_27.json"
    fmt_forecast = ROOT / "config" / "formats" / "forecast_post_h_2027.json"

    reports = []
    for key in ["dragapult_ex_las_vegas", "mega_lucario_hariyama_las_vegas"]:
        rep = build_coverage_report(key, fmt_official)
        reports.append(rep)
        print(f"[{rep.deck_name}] resolved={rep.resolved_entries} | todo={len(rep.todo_entries)} | legal_to_play={rep.legal_to_play}")
        for item in rep.todo_entries:
            print("   TODO:", item)

    # Check forecast format blocks tournament play
    forecast_rep = build_coverage_report("dragapult_ex_las_vegas", fmt_forecast)
    assert not forecast_rep.legal_to_play, "Forecast format must not allow tournament-legal play"

    # Check 3-prize Mega Evolution ex KO rule
    assert prize_value_for_card(is_mega_ex=True) == 3
    assert prize_value_for_card(is_ex=True) == 2
    assert prize_value_for_card() == 1

    # Check Coaching Mode undo guard
    reg = ReplaySession(seed=1, deck1_id="mega_lucario", deck2_id="dragapult", mode="regular")
    reg.apply_action("Attach Fighting Energy")
    try:
        reg.undo_last()
        raise AssertionError("Regular mode should forbid undo")
    except PermissionError:
        pass

    coach = ReplaySession(seed=1, deck1_id="mega_lucario", deck2_id="dragapult", mode="coaching")
    coach.apply_action("Attach Fighting Energy")
    assert coach.undo_last() == "Attach Fighting Energy"

    # Check Prize-Map Coach
    pm = evaluate_board_denial(
        your_prizes_left=3,
        opp_prizes_left=3,
        your_board=[PokemonSlot("Mega Lucario ex", 340, 0, prizes=3, is_active=True)],
        opp_board=[PokemonSlot("Dragapult ex", 320, 0, prizes=2, is_active=True)],
    )
    assert pm["denial_warnings"], "Expected lethal 3-prize Mega warning at 3 prizes left"

    out_path = ROOT / "data" / "coverage_report.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps([r.__dict__ for r in reports], indent=2),
        encoding="utf-8",
    )
    print(f"\nStage 2 gates PASSED. Saved {out_path}")


if __name__ == "__main__":
    main()
