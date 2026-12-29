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

## Stages 5–6: Search, Trainer & Drills (Baseline Completed)
- Added hidden-information search, resumable trainer, and promotion gate (`src/ai/search.py`, `src/ai/trainer.py`).
- Added expert registry, opening-hand/prize drills (`src/coach/drills.py`), and rotation diff tool (`scripts/rotation_diff.py`).
