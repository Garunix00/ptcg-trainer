# PTCG Trainer - Project Progress

## Hardware Baseline
- OS: Windows 11 | Python 3.12.4
- CPU: Intel Core i3-1115G4 (2 physical cores / 4 logical threads)
- RAM: 8 GB total (~1.12 GB free with normal apps open) | Disk: ~74.4 GB free

## Stage 1 (Completed)
- Cloned `gemelom/ptcg-engine` into `external/ptcg-engine` (editable install) and patched Windows backslash import bug.
- Verified `ptcg-engine` suite: 489/490 passing.
- Cached TCGdex English H/I/J legal pool (3,381 printings / 1,459 unique legal names).

## Phase 0: Architecture & Truthfulness Cleanup (Completed)
- Separated `SPEC_ONLY` specs from `ENGINE_VERIFIED` cards in `verified_cards.json` and `legal_pool.py`.
- Eliminated substring-matching bugs, enforced hard deck blocking, added `private_notes/` to `.gitignore`, and built one-command `scripts/update_format.py`.
- Implemented 2026 TPCi Bo3 clock rules (50 min round, +3 extra turns, 15 min overtime cap).

## Stage 2: Playable Mega Lucario ex vs. Dragapult ex + Core Coach (Completed)
- Batch 1: Clone-safe `src/cards/plugin_loader.py` + 7 upstream engine bug fixes (Munkidori, Dudunsparce, Dragapult ex simultaneous KO, Fezandipiti ex Cruel Arrow, Dunsparce, Buddy-Buddy Poffin, Crispin/Unfair Stamp determinism) + 21 verified cards.
- Batch 2: Implemented 7 Dragapult + shared cards (Meowth ex, Shaymin, Rosa's Encouragement, Judge, Poke Pad, Crushing Hammer, Risky Ruins bench-entry hook); passed 100/100 Dragapult mirror fuzz games (36.28 games/sec, 37.4 MB RAM).
- Batch 3: Implemented 11 Mega Lucario ex / Hariyama cards (including 3-prize Mega KO rule and evolution damage carryover hook); passed 200/200 matchup fuzz games (40.61 games/sec, 37.7 MB RAM).
- Batch 4: Real `EngineSession` & `BestOfThreeMatch` (Coaching-only deterministic Undo, JSON replay, masked observations), `BaselineAgent` (random/basic/strong), live `analyze_live_position()` Coach with exact hypergeometric opponent threat & draw/prize odds, and interactive CLI (`scripts/play_stage2.py`).

## Next: Stage 3 (Awaiting Approval)
- Upgrade `src/web/app.py` into a playable local browser match UI showing cached TCGdex card images, live Prize-Map/Threat Coach, Regular vs. Coaching Undo, and odds-hide switch.
- Build real Board Position Editor (constructing true `ptcg-engine` states) and Format Switcher (`Standard 2026-27`, `Post-H Forecast`, `Flowing Fists Unreleased`).
