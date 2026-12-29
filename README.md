# PTCG Trainer

An offline-first **Pokémon Trading Card Game (PTCG) match simulator and strategy coach** built on top of [`ptcg-engine`](https://github.com/gemelom/ptcg-engine), featuring a local browser playmat, 21 playable Standard meta decks, a live hypergeometric strategy coach, a real board position editor, and replay tools.

---

## Features

### Playable Local Browser UI (`/`)
- **PTCGL-style Playmat:** Centered Active Pokémon, 5-slot Benches (with automatic 8-slot expansion for **Area Zero Underdepths**), Stadium zone, Trainer play zone, and official Active + Bench game setup phase.
- **Interactive Controls:** Drag-and-drop cards from hand, click-to-act Pokémon action menu, Visual Card Picker with full-deck **Prize Check**, and a **Card Inspector** zoom modal showing attached Energy/Tools with direct Ability and Attack buttons.
- **Game Feedback:** Effective attack damage previews (accounting for Weakness, Resistance, and modifiers like Premium Power Pro), coin flip graphics, status badges (Poison/Sleep/Retreat lock), and full match logs.
- **Coaching Mode vs. Regular Mode:** Deterministic Undo in Coaching Mode, toggleable odds display, and optional **Best-of-3** matches with 2026 TPCi clock rules (50-minute round, +3 extra turns, 15-minute overtime cap).

### Live Strategy Coach
- **Prize-Map & Board Denial Evaluator:** Evaluates prize races and multi-prize KO lines.
- **Opponent Threat Estimator:** Exact hypergeometric draw/prize odds and incoming KO threat analysis.
- **AI Opponents:** Selectable Random, Basic, and Strong heuristic agents (`src/ai/baseline_agent.py`), plus hidden-information search and training utilities (`src/ai/search.py`, `src/ai/trainer.py`).

### Board Position Editor (`/editor`)
- Construct real, `StateChecker`-validated `ptcg-engine` board states from scratch or presets.
- Run the Live Coach on any custom board state, save positions, or click **Play From Here** to practice tricky endgames.

### Format Switcher, Replay Hub (`/hub`), & Deck Tools (`/tools`)
- **Formats:** Switch between `Standard 2026-27 (H-I-J)`, `Post-H Forecast`, and `Flowing Fists (Unreleased)` and check deck legality.
- **Replays:** Save match replays, inspect them step-by-step, and resume play from any point.
- **Deck Importer & Offline OCR:** Paste TCG Live decklists or upload decklist screenshots (processed offline via RapidOCR) with card-by-card legality and engine-implementation verification.

---

## Playable Standard Meta Roster (21 Decks)

| | Archetypes | |
|---|---|---|
| Mega Lucario ex / Hariyama | Dragapult ex (Las Vegas H-I-J) | N's Zoroark ex (TEF-POR) |
| Basic Box (Mega Kangaskhan ex) | Slowking (Seek Inspiration) | Mega Excadrill ex (Metang / Genesect) |
| Crustle (Mysterious Rock Inn Wall) | Ogerpon Meganium (Forest of Vitality) | Dragapult Dusknoir (Cursed Blast) |
| Dragapult Blaziken (Seething Spirit) | Mega Rayquaza ex (Legendary Pyroduct) | Alakazam Dudunsparce (Powerful Hand) |
| Talonflame Dusknoir (Ignition) | Hide 'n' Sneak (Dhelmise) | Team Rocket's Honchkrow |
| Festival Lead (Dipplin / Thwackey) | Mega Sharpedo ex (Toxtricity / Pecharunt) | Cynthia's Garchomp ex (Roserade) |
| Ethan's Typhlosion (Buddy Blast) | Mega Venusaur ex (Solar Transfer) | Mega Starmie ex (Salvatore / Mega Froslass) |

---

## Quick Start

### Prerequisites
- **Python 3.12+**
- **Git**

### 1. Clone and set up a virtual environment

```bash
git clone https://github.com/Garunix00/ptcg-trainer.git
cd ptcg-trainer
python -m venv .venv
```

Activate the virtual environment:

- **Windows (PowerShell):**
  ```powershell
  .\.venv\Scripts\Activate.ps1
  ```
- **macOS / Linux:**
  ```bash
  source .venv/bin/activate
  ```

### 2. Install Python dependencies

```bash
pip install -r requirements.txt
```

### 3. Install `ptcg-engine`

This project uses [`gemelom/ptcg-engine`](https://github.com/gemelom/ptcg-engine) as its underlying rules engine (kept in `external/ptcg-engine`, which is gitignored):

```bash
git clone https://github.com/gemelom/ptcg-engine.git external/ptcg-engine
pip install -e external/ptcg-engine
```

> **Windows Note:** Upstream `ptcg-engine` converts card module paths with `.replace("/", ".")` in `external/ptcg-engine/src/ptcg/core/card_registry.py`, which misses Windows backslashes (`\`). On Windows, run the included patcher once to fix card loading:
> ```powershell
> python scripts/stage1_patch_and_bench.py
> ```

### 4. (Optional) Cache card artwork from TCGdex

To display official card images on the local playmat, cache artwork for all 21 decks into `data/tcgdex_cache/`:

```bash
python scripts/cache_all_deck_images.py
```

### 5. Launch the Trainer

Start the local web UI (opens automatically in your browser at `http://127.0.0.1:8000`):

```bash
python scripts/run_ui.py
```

Useful flags:
- `--port 8000` — Choose a preferred port (auto-falls back to the next open port if in use).
- `--no-browser` — Start the server without opening a browser tab automatically.

Or try the interactive terminal trainer:

```bash
python scripts/play_stage2.py
```

---

## Running Tests

Run the project's test suite (100+ unit, engine-rule, fuzz, and UI API tests):

```bash
pytest tests/
```

---

## Project Structure

```text
ptcg-trainer/
├── config/
│   ├── decks/             # 21 Standard meta deck definitions (JSON)
│   ├── formats/           # Rotation/format definitions & set-code overrides
│   └── experts_registry.json
├── data/
│   └── coverage_report.json
├── scripts/               # UI launcher, artwork cacher, CLI trainer, fuzz & health scripts
├── src/
│   ├── ai/                # Baseline agents, evaluator, hidden-info search, trainer
│   ├── cards/             # Clone-safe card plugin loader & verified Standard card implementations
│   ├── coach/             # Live coach, prize-map evaluator, threat estimator, drills
│   ├── deck_io/           # TCG Live deck parser, offline OCR importer, format checker, storage
│   ├── engine_adapter/    # Real ptcg-engine match adapter & board position builder
│   └── web/               # FastAPI server, session manager, and browser UI static assets
└── tests/                 # Automated test suite
```

---

## Credits & Disclaimer

- Rules simulation engine powered by [`gemelom/ptcg-engine`](https://github.com/gemelom/ptcg-engine) (MIT License).
- Card catalog metadata and artwork fetched locally via the [TCGdex API](https://tcgdex.dev/).
- **Disclaimer:** This is an unofficial, non-commercial, fan-made training project. Pokémon, Pokémon TCG, card names, and card artwork are trademarks and copyrights of Nintendo, Creatures Inc., GAME FREAK inc., and The Pokémon Company International. This project is not affiliated with, endorsed, or sponsored by them.

## License

Licensed under the [MIT License](LICENSE).
