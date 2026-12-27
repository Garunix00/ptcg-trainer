import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.cards.legal_pool import check_card

for name in ["Ultra Ball", "Boss's Orders", "Judge", "Mega Lucario ex", "N's Zoroark ex"]:
    print(check_card(name))
