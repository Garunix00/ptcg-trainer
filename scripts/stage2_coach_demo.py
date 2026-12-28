import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.coach.prize_map import PokemonSlot, evaluate_board_denial
from src.coach.threat_estimator import estimate_opponent_threats
from src.engine_adapter.match_adapter import MatchClock, ReplaySession


def main() -> None:
    session = ReplaySession(seed=20261203, deck1_id="mega_lucario_hariyama_las_vegas", deck2_id="dragapult_ex_las_vegas", mode="coaching")
    clock = MatchClock()

    your_board = [
        PokemonSlot("Mega Lucario ex", hp=340, damage_counters=6, prizes=3, is_active=True),
        PokemonSlot("Riolu", hp=70, damage_counters=1, prizes=1),
        PokemonSlot("Solrock", hp=110, damage_counters=0, prizes=1),
    ]
    opp_board = [
        PokemonSlot("Dragapult ex", hp=320, damage_counters=12, prizes=2, is_active=True),
        PokemonSlot("Drakloak", hp=90, damage_counters=0, prizes=1),
        PokemonSlot("Fezandipiti ex", hp=210, damage_counters=0, prizes=2),
    ]

    pm = evaluate_board_denial(your_prizes_left=4, opp_prizes_left=3, your_board=your_board, opp_board=opp_board)
    threats = estimate_opponent_threats(
        opp_prizes_left=3,
        opp_known_deck="Dragapult ex",
        opp_discard_boss_count=1,
        opp_discard_stamp_count=0,
        your_active_hp=280,
        your_bench_low_hp_count=1,
        your_hand_size=6,
    )

    print("=== Stage 2 Coaching Demo (Bo3 Clock Remaining: 50:00) ===")
    print("Your easiest prize map:", pm["your_easiest_map"])
    print("Opponent easiest prize map:", pm["opponent_easiest_map"])
    print("Denial warnings:", pm["denial_warnings"])
    print("Threat reliability:", threats["reliability"])
    for t in threats["threats"]:
        print(f"  - [{t.estimated_likelihood:.0%}] {t.name}: {t.mitigation} (Cost: {t.play_around_cost})")

    session.apply_action("Attach Fighting Energy to Mega Lucario ex", elapsed_seconds=25, active_player=1)
    undone = session.undo_last()
    print(f"Coaching undo test: reverted '{undone}' (clock elapsed: {clock.p1_spent_seconds}s)")


if __name__ == "__main__":
    main()
