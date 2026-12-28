import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENGINE_DIR = ROOT / "external" / "ptcg-engine"
CACHE_DIR = ROOT / "data" / "tcgdex_cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)


def hr(title: str) -> None:
    print("\n" + "=" * 60)
    print(f" {title}")
    print("=" * 60)


def run_cmd(args: list[str], cwd: Path, timeout: int = 120) -> None:
    res = subprocess.run(args, cwd=str(cwd), capture_output=True, text=True, timeout=timeout)
    if res.stdout:
        print(res.stdout[-2500:])
    if res.stderr:
        print("STDERR:", res.stderr[-1000:])
    print(f"Exit code: {res.returncode}")


def main() -> None:
    hr("1. PYTEST FROM INSIDE external/ptcg-engine (max 3 failures)")
    run_cmd([sys.executable, "-m", "pytest", "-q", "--maxfail=3", "--tb=short"], cwd=ENGINE_DIR)

    hr("2. PRESET DECK TIMING TEST")
    run_cmd([sys.executable, "-m", "pytest", "-q", "--durations=10", "tests/test_preset_decks.py"], cwd=ENGINE_DIR)

    hr("3. CORE FILES, DECKS & CARD COVERAGE")
    for sub in ["src/ptcg/core", "src/ptcg/decks"]:
        p = ENGINE_DIR / sub
        files = sorted(f.name for f in p.iterdir()) if p.exists() else ["(missing)"]
        print(f"{sub}/ -> {files}")

    cards_dir = ENGINE_DIR / "src" / "ptcg" / "cards"
    if cards_dir.exists():
        card_files = list(cards_dir.rglob("*.py"))
        print(f"src/ptcg/cards/ python files: {len(card_files)}")

    cov_script = ENGINE_DIR / "scripts" / "card_test_coverage.py"
    if cov_script.exists():
        print("\n--- card_test_coverage.py (first 30 lines) ---")
        res = subprocess.run([sys.executable, str(cov_script)], cwd=str(ENGINE_DIR), capture_output=True, text=True, timeout=60)
        lines = (res.stdout or res.stderr).splitlines()
        print("\n".join(lines[:30]))
        if len(lines) > 30:
            print(f"... ({len(lines) - 30} more lines)")

    hr("4. ENGINE API FILES (for exact speed & clone benchmark)")
    for rel, max_lines in [
        ("src/ptcg/__init__.py", 60),
        ("tests/test_raw_env.py", 80),
        ("tests/test_preset_decks.py", 50),
    ]:
        fpath = ENGINE_DIR / rel
        print(f"\n--- {rel} ---")
        if fpath.exists():
            lines = fpath.read_text(encoding="utf-8", errors="replace").splitlines()
            print("\n".join(lines[:max_lines]))
        else:
            print("(not found)")

    hr("5. TCGDEX IMAGE DOWNLOAD FIX & STORAGE PROJECTION")
    from tcgdexsdk import TCGdex
    from tcgdexsdk.enums import Extension, Quality

    sdk = TCGdex("en")
    sizes = []
    for cid in ["sv05-001", "sv08-001", "sv08.5-001"]:
        card = sdk.card.getSync(cid)
        resp = card.get_image(Quality.LOW, Extension.WEBP)
        raw = resp.read() if hasattr(resp, "read") else bytes(resp)
        out = CACHE_DIR / f"{cid}.webp"
        out.write_bytes(raw)
        sizes.append(len(raw))
        print(f"Saved {out.name}: {len(raw) / 1024:.1f} KB")

    avg_kb = (sum(sizes) / len(sizes)) / 1024 if sizes else 0
    print(f"Average LOW WebP image: {avg_kb:.1f} KB -> ~{(avg_kb * 3381) / 1024:.1f} MB for all 3,381 H/I/J cards")


if __name__ == "__main__":
    main()
