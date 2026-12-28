from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.ai.baseline_agent import BaselineAgent
from src.coach.live_coach import analyze_live_position
from src.deck_io.storage import save_game_replay
from src.engine_adapter.match_adapter import (
    BestOfThreeMatch,
    EngineSession,
    load_config_deck_lines,
)
from ptcg.core.enums import PlayerId


def print_board(session: EngineSession, human: PlayerId) -> None:
    obs = session.observe(human)
    me = obs["self"]
    opp = obs["opponent"]
    print("\n" + "=" * 72)
    print(
        f"Turn {obs['turn_number']} | Clock: {session.clock.format_remaining()} | "
        f"Mode: {session.mode.upper()} | Your Prizes: {me['prize_count']} | Opp Prizes: {opp['prize_count']}"
    )
    if obs.get("stadium"):
        print("Stadium:", obs["stadium"][0]["name"])
    if me.get("fighting_damage_bonus", 0) > 0:
        print(f"Active Buff: +{me['fighting_damage_bonus']} Fighting damage to Opp Active (Premium Power Pro)")
    print("OPP ACTIVE:", [(m["name"], f"{m['hp']} HP", m["energy"], m["tool"]) for m in opp["active"]])
    print("OPP BENCH: ", [(m["name"], f"{m['hp']} HP", m["energy"]) for m in opp["bench"]])
    print(f"OPP Hand: {opp['hand_count']} | Deck: {opp['deck_count']} | Discard: {len(opp['discard'])}")
    print("-" * 72)
    print("YOUR ACTIVE:", [(m["name"], f"{m['hp']} HP", m["energy"], m["tool"]) for m in me["active"]])
    print("YOUR BENCH: ", [(m["name"], f"{m['hp']} HP", m["energy"]) for m in me["bench"]])
    print("YOUR HAND:  ", [c["name"] for c in (me["hand"] or [])])
    print(f"YOUR Deck: {me['deck_count']} | Discard: {len(me['discard'])}")
    print("=" * 72)


def print_coach_panel(
    session: EngineSession,
    human: PlayerId,
    your_counts: dict[str, int],
    opp_counts: dict[str, int],
    opp_name: str,
    hide_odds: bool,
) -> None:
    obs = session.observe(human)
    snap = analyze_live_position(
        obs,
        your_deck_counts=your_counts,
        opp_deck_counts=opp_counts,
        opp_archetype=opp_name,
        hide_odds=hide_odds,
    )
    print("\n--- LIVE COACH (BOARD DENIAL & PRIZE MAPS) ---")
    print("Your easiest map:", " -> ".join(snap["your_easiest_map"]) or "none")
    print("Opp easiest map: ", " -> ".join(snap["opponent_easiest_map"]) or "none")
    if snap["denial_warnings"]:
        for w in snap["denial_warnings"]:
            print("  [!] WARNING:", w)
    else:
        print("  [OK] No immediate lethal prize-map leaks detected.")

    print(f"Threat model: {snap['threat_reliability']}")
    for t in snap["threats"][:4]:
        print(
            f"  - [{t.estimated_likelihood:.0%} next / {(t.in_hand_prob or 0):.0%} in hand] "
            f"{t.name}: {t.mitigation} (Cost: {t.play_around_cost})"
        )
    if not hide_odds:
        print(f"Est. Win Prob: {snap['win_prob_pct']}% ({snap['win_prob_reliability']})")
        odds = snap.get("draw_and_prize_odds", {})
        if odds:
            top_items = list(odds.items())[:4]
            parts = [
                f"{k}: {v['draw_next_card_pct']}% draw / {v['at_least_one_prized_pct']}% prized"
                for k, v in top_items
            ]
            print("Key Odds:", " | ".join(parts))


def main() -> None:
    parser = argparse.ArgumentParser(description="Play Mega Lucario ex vs Dragapult ex (Stage 2 CLI).")
    parser.add_argument("--deck", choices=["lucario", "dragapult"], default="lucario")
    parser.add_argument("--mode", choices=["coaching", "regular"], default="coaching")
    parser.add_argument("--ai", choices=["random", "basic", "strong"], default="strong")
    parser.add_argument("--bo3", action="store_true", help="Run a Best-of-Three match with shared 50m clock.")
    parser.add_argument("--hide-odds", action="store_true", help="Hide win/draw/prize odds for tournament practice.")
    parser.add_argument("--seed", type=int, default=2027)
    args = parser.parse_args()

    luc_lines, luc_counts = load_config_deck_lines("mega_lucario_hariyama_las_vegas")
    pult_lines, pult_counts = load_config_deck_lines("dragapult_ex_las_vegas")

    if args.deck == "lucario":
        d1_lines, d1_counts, d1_name = luc_lines, luc_counts, "Mega Lucario ex / Hariyama"
        d2_lines, d2_counts, d2_name = pult_lines, pult_counts, "Dragapult ex"
    else:
        d1_lines, d1_counts, d1_name = pult_lines, pult_counts, "Dragapult ex"
        d2_lines, d2_counts, d2_name = luc_lines, luc_counts, "Mega Lucario ex / Hariyama"

    match = BestOfThreeMatch(
        deck1_lines=d1_lines,
        deck2_lines=d2_lines,
        base_seed=args.seed,
        mode=args.mode,
        deck1_name=d1_name,
        deck2_name=d2_name,
    )
    ai = BaselineAgent(level=args.ai, seed=args.seed + 7)
    coach_ai = BaselineAgent(level="strong", seed=args.seed + 99)
    human = PlayerId.PLAYER1

    while not match.is_match_over:
        session = match.start_next_game()
        print(f"\n>>> Starting Game {match.game_number}: {d1_name} (You) vs {d2_name} (AI:{args.ai})")

        while not session.done:
            actor = session.acting_player
            if actor != human:
                obs_ai = session.observe(actor)
                ai_idx = ai.select_action_index(obs_ai, session.last_info)
                label = session.describe_action(session.available_actions[ai_idx])
                session.step_index(ai_idx, elapsed_seconds=4)
                print(f"  [AI] {label}")
                continue

            print_board(session, human)
            if args.mode == "coaching":
                print_coach_panel(session, human, d1_counts, d2_counts, d2_name, args.hide_odds)

            prompt = session.last_info.get("prompt")
            if prompt and getattr(prompt, "tips", None):
                print(f"\nPROMPT: {prompt.tips}")

            avail = session.available_actions
            show_n = min(len(avail), 25)
            print("\nLegal Actions:")
            for i in range(show_n):
                print(f"  [{i}] {session.describe_action(avail[i])}")
            if len(avail) > show_n:
                print(f"  ... ({len(avail) - show_n} more choices; enter index 0..{len(avail)-1})")

            cmds = "number | 'coach' (ask advice) | 'undo' (coaching only) | 'save' | 'quit'"
            t_prompt = time.perf_counter()
            raw = input(f"\nYour move ({cmds}): ").strip().lower()
            elapsed = max(1, int(time.perf_counter() - t_prompt))

            if raw in ("q", "quit"):
                print("Exited match.")
                return
            if raw == "save":
                p = save_game_replay(f"stage2_g{match.game_number}", session.export_replay())
                print(f"Saved replay to {p}")
                continue
            if raw == "undo":
                try:
                    ok = session.undo_to_player_turn(human)
                    print("Reverted to your previous decision." if ok else "Nothing to undo yet.")
                except PermissionError as exc:
                    print(f"BLOCKED: {exc}")
                continue
            if raw == "coach":
                if args.mode != "coaching":
                    print("Pre-move advice is disabled in Regular Mode.")
                else:
                    rec_idx = coach_ai.select_action_index(session.observe(human), session.last_info)
                    print(f"COACH SUGGESTION: [{rec_idx}] {session.describe_action(avail[rec_idx])}")
                continue

            try:
                choice = int(raw)
                if not (0 <= choice < len(avail)):
                    raise ValueError
            except ValueError:
                print("Enter a valid action number or command.")
                continue

            # Optional post-move coaching feedback
            rec_idx = coach_ai.select_action_index(session.observe(human), session.last_info) if args.mode == "coaching" else choice
            chosen_label = session.describe_action(avail[choice])
            rec_label = session.describe_action(avail[rec_idx])
            session.step_index(choice, elapsed_seconds=elapsed)
            if args.mode == "coaching" and chosen_label != rec_label and not session.last_info.get("is_choosing_card"):
                print(f"  [Coach Note] You chose '{chosen_label}'; coach preferred '{rec_label}'.")

        match.record_game_result(session)
        win_label = d1_name if session.winner == PlayerId.PLAYER1 else (d2_name if session.winner == PlayerId.PLAYER2 else "TIME DRAW")
        print(f"\n=== Game {match.game_number} finished! Winner: {win_label} (Match: {match.p1_wins}-{match.p2_wins}-{match.ties}) ===")
        if not args.bo3:
            break

    print(f"\nMatch Result: {match.match_winner} ({match.p1_wins}-{match.p2_wins}-{match.ties}) | Clock: {match.clock.format_remaining()}")


if __name__ == "__main__":
    main()
