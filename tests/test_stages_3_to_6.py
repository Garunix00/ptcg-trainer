import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.ai.evaluator import ValueWeights
from src.ai.search import CandidateAction, select_best_action
from src.coach.drills import expand_deck, run_opening_hand_drill
from src.deck_io.importer import check_entries_legality, parse_tcglive_text


def test_importer_and_legality_gates() -> None:
    raw = "4 Dreepy TWM 128\n3 Mega Lucario ex MEG 77"
    entries = check_entries_legality(
        parse_tcglive_text(raw),
        ROOT / "config" / "formats" / "standard_2026_27.json",
    )
    assert len(entries) == 2

    by_name = {e.name: e for e in entries}
    assert by_name["Dreepy"].catalog_status.startswith("LEGAL")
    assert by_name["Dreepy"].engine_status != "VERIFIED"
    assert by_name["Dreepy"].status != "LEGAL"

    assert by_name["Mega Lucario ex"].catalog_status.startswith("LEGAL")
    assert by_name["Mega Lucario ex"].engine_status == "VERIFIED"
    assert by_name["Mega Lucario ex"].status == "LEGAL"


def test_stage4_meta_registry_has_11_entries() -> None:
    meta = json.loads(
        (ROOT / "config" / "decks" / "stage4_top10_meta.json").read_text(encoding="utf-8-sig")
    )
    assert len(meta["decks"]) == 11
    assert "n_zoroark_ex" in meta["decks"]


def test_stage5_search_prefers_protecting_mega() -> None:
    base = {
        "prize_diff": -1.0,
        "mega_lethal_risk": 1.0,
        "low_hp_bench_risk": 1.0,
        "active_hp_ratio": 0.8,
        "opp_active_hp_ratio": 0.65,
        "gust_threat": 0.44,
        "board_advantage": 0.0,
    }
    candidates = [
        CandidateAction("Greedy KO", {"opp_active_hp_ratio": -0.4}),
        CandidateAction("Retreat behind 1-prizer", {"mega_lethal_risk": -1.0, "active_hp_ratio": 0.2}),
    ]
    best, meta = select_best_action(base, candidates, ValueWeights(), time_budget_seconds=1.0, max_determinizations=50)
    assert best.name == "Retreat behind 1-prizer"
    assert meta["samples_run"] >= 1


def test_stage6_opening_hand_drill_counts() -> None:
    cards = expand_deck(ROOT / "config" / "decks" / "stage2_matchup.json", "mega_lucario_hariyama_las_vegas")
    assert len(cards) == 60
    drill = run_opening_hand_drill(cards, seed=7, trials=100)
    assert len(drill["sample_hand"]) == 7
    assert len(drill["sample_prizes_hidden_check"]) == 6
