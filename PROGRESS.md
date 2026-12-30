# PTCG Trainer - Project Progress

## Stage 1: Engine Integration & Legal Pool (Completed)
- Integrated `gemelom/ptcg-engine` (`external/ptcg-engine`, editable install) with an automated Windows backslash import patch (`scripts/stage1_patch_and_bench.py`).
- Built TCGdex English H/I/J legal pool cache and set-code mapping (`scripts/build_legal_pool.py`, `scripts/build_set_code_map.py`).

## Phase 0: Architecture & Verification Gates (Completed)
- Separated `SPEC_ONLY` specs from `ENGINE_VERIFIED` cards in `src/cards/verified_cards.json` and `src/cards/legal_pool.py`.
- Enforced exact card matching and hard deck blocking for unverified cards, added `scripts/update_format.py`, and implemented 2026 TPCi Bo3 clock rules (50 min round, +3 extra turns, 15 min overtime cap).

## Stage 2: Playable Matchup Engine, AI & Core Coach (Completed)
- Built clone-safe `src/cards/plugin_loader.py` with upstream rule fixes and verified Mega Lucario ex / Hariyama and Dragapult ex card implementations.
- Verified stability via 100-game Dragapult mirror and 200-game Mega Lucario vs. Dragapult fuzz tests.
- Implemented `EngineSession` & `BestOfThreeMatch` (Coaching-only deterministic Undo, JSON replay, masked observations), `BaselineAgent` (`random` / `basic` / `strong`), hypergeometric Live Coach (`analyze_live_position()`), and CLI trainer (`scripts/play_stage2.py`).

## Stage 3: Local Browser UI, Position Editor & Replay Hub (Completed)
- **Playable Web UI (`/`):** PTCGL-style playmat with cached TCGdex artwork, Live Coach sidebar, effective attack damage previews, Regular vs. Coaching Undo, odds-hide switch, and Bo3 match flow.
- **Board Position Editor (`/editor`):** Constructs real `StateChecker`-validated `ptcg-engine` states with presets, Live Coach analysis, and "Play From Here".
- **Format Switcher & Replay Hub (`/hub`):** Supports `Standard 2026-27`, `Post-H Forecast`, and `Flowing Fists (Unreleased)`, deck legality checks, and step-by-step replay inspection/resume.
- **Deck Importer (`/tools`):** TCG Live text import and offline RapidOCR screenshot import with card-by-card confirmation.

## Stage 4: Full 21-Deck Standard Meta Roster & Interactive UI Upgrades (Completed)
- Completed all 7 card implementation batches covering **21 playable Standard meta decks**, including N's Zoroark ex, Basic Box (Mega Kangaskhan ex) with Area Zero 8-bench, Slowking, Mega Excadrill ex, Crustle, Ogerpon Meganium, Dragapult Dusknoir/Blaziken, Mega Rayquaza ex, Alakazam Dudunsparce, Talonflame Dusknoir, Hide 'n' Sneak, Team Rocket's Honchkrow, Festival Lead, Mega Sharpedo ex, Cynthia's Garchomp ex, Ethan's Typhlosion, Mega Venusaur ex, and Mega Starmie ex.
- Added full-roster artwork cacher (`scripts/cache_all_deck_images.py`), official Active + Bench setup phase, Visual Card Picker with full-deck Prize Check, drag-and-drop hand play, click-to-act Pokémon menu, Click-to-Inspect card zoom modal (with attached cards & direct ability/attack triggers), coin flip graphic, and status/retreat-lock badges.

## Post-Stage 4 Cleanup & Playtest Fixes (Completed)
- Added pre-setup opening coin flip with First/Second choice, universal `flip_coin` logging & coin flip overlay, full 21-deck replay resume lookup, and custom imported decks in playmat selectors.
- Fixed *Munkidori* *Mind Bend* Confusion attack coin flips, *Team Rocket's Articuno* *Repelling Veil* vs *Phantom Dive* bench damage counters, Special Condition UI badges, and UTF-8 `Poké` text rendering.

## Stage 5A: 21-Deck Resumable Matchup Matrix & Hub Heatmap (Completed)
- Built `src/ai/benchmark_matrix.py`, `scripts/bench_stage5_matrix.py`, `/api/benchmarks`, and the `/hub` interactive 21-deck matchup heatmap with anomaly tracking and single-game repro commands.
- Fixed *Academy at Night* infinite-loop edge cases and verified multi-seed matchup sweeps.

## Stage 5B: Master AI, Self-Play Value Trainer & Pro Live Coach (Completed)
- Implemented `MasterAgent` (`master` tier) combining masked-`obs` hidden-information determinization (`src/engine_adapter/determinizer.py`), Standard 2026–27 archetype policies (`src/ai/archetype_policies.py`), bounded multi-step turn search with 1.5-ply opponent counter-turn + self-revenge evaluation (`src/ai/search.py`), and a 36-feature residual NumPy MLP value network (`src/ai/evaluator.py`, shipped with trained `v5b_gen1` weights).
- Built resumable `ptcg.traj.v1` self-play trainer (`src/ai/trainer.py`, `scripts/train_stage5b.py`) with whole-game grouped train/val splits, regularized anchored Adam + Platt calibration, SHA-256 verification, and `--rollback`.
- Upgraded Coaching Mode (`src/coach/live_coach.py`, `src/coach/expert_knowledge.py`, `config/experts_registry.json`, Playmat/Editor/Hub UI) with Top-3 search-backed lines, 5-tier Move-Equity grading, post-game mistake review (pruned on Undo), `hide_odds` redaction, confined local `private_notes/` reader, and strict Regular Mode HTTP `403` isolation.
- Verified at **142 passing tests** (`pytest tests/`) and **35–13 (72.9%, 0 draws, 0 crashes)** across 48 unseen-seed games (`v5b_gen1` vs. untouched `BaselineAgent("strong")`).

## Remaining Roadmap (What the App Still Needs)
- [ ] Run extended `--preset overnight` self-play training and deepen multi-turn combo planning (*Cursed Blast* + *Phantom Dive*, *Adrena-Brain*, *Solar Transfer*).
- [ ] Run a deep 21-deck `master` matchup matrix sweep to tune remaining archetype-specific lines and hard-counter matchups.
- [ ] Populate `data/drills/` with curated tactical puzzles and wire an interactive Drill Mode UI.
- [ ] Add an in-app Decklist Builder / Editor inside `/tools`.
- [ ] Re-cache newly released `DLR`/`PBL`/`CRI` artwork as TCGdex updates, track upcoming Standard sets/rotation, and keep `config/experts_registry.json` current.
- [ ] Add GitHub Actions CI (`pytest tests/`), surface active champion model version in the UI, polish narrow-screen layout, and tidy minor edge cases (`makeGradeBadge` empty fallback).
