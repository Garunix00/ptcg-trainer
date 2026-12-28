# PTCG Trainer - Project Progress

## Hardware Baseline
- OS: Windows 11 | Python 3.12.4
- CPU: Intel Core i3-1115G4 (2 physical cores / 4 logical threads)
- RAM: 8 GB total (~1.12 GB free with normal apps open) | Disk: ~74.4 GB free

## Stage 1 (Completed)
- Cloned `gemelom/ptcg-engine` into `external/ptcg-engine` (editable install) and patched Windows backslash import bug.
- Verified `ptcg-engine` suite: 489/490 passing (1 cosmetic Windows terminal test).
- Measured Dragapult ex mirror baseline: 8.28 games/sec (1,836 steps/sec, 0.545 ms/step, 57.9 MB RSS, 2.53 ms pickle snapshot).
- Cached TCGdex English H/I/J legal pool (3,381 printings / 1,459 unique legal names).

## Phase 0: Architecture & Truthfulness Cleanup (Completed)
- Separated `SPEC_ONLY` helpers from `ENGINE_VERIFIED` cards in `stage2_manifest.json` and `legal_pool.py`.
- Fixed `ptcg-engine` class instantiation lookup and eliminated substring matching bugs (`Switch` vs `Switch Cart`).
- Enforced Pok?mon (exact set/num or verified same-text alt-art) vs. Trainer/Basic Energy (exact name) matching rules.
- Enforced hard deck blocking in `validate_deck_for_play()` and `/confirm-deck`, plus sanitized OCR upload filenames.
- Updated `MatchClock` to current 2026 TPCi Bo3 rules (50 min round, +3 extra turns, 15 min overtime clock).
- Switched `drills.py` to dynamic Basic Pok?mon lookup from `legal_pool_hij.json`.
- Stripped UTF-8 BOMs, protected `private_notes/` in `.gitignore`, and added one-command `scripts/update_format.py`.

## Next: Stage 2 (Real Engine Playability & Core Coach)
- Audit existing Dragapult ex cards in `ptcg-engine` (fixing upstream bugs like `Fezandipiti ex` Cruel Arrow).
- Implement missing Mega Lucario ex / Hariyama and Dragapult ex cards as real `ptcg-engine` classes with 3-prize Mega KO tests.
- Wire `EngineSession` around `PokemonTCG` with turn-boundary pickle undo (coaching mode only) and 200-game crash-free fuzzing.
- Connect `prize_map.py`, `threat_estimator.py` (true hypergeometric odds), and a real rule-based baseline AI to live engine state.
