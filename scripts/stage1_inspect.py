import json
import os
import pkgutil
import platform
import subprocess
import sys
import time
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parent.parent
ENGINE_DIR = ROOT / "external" / "ptcg-engine"
CACHE_DIR = ROOT / "data" / "tcgdex_cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)


def hr(title: str) -> None:
    print("\n" + "=" * 60)
    print(f" {title}")
    print("=" * 60)


def check_system() -> None:
    hr("1. SYSTEM & PYTHON CHECK")
    vm = psutil.virtual_memory()
    disk = psutil.disk_usage(str(ROOT))
    print(f"OS:           {platform.platform()}")
    print(f"Python:       {sys.version.split()[0]}")
    print(f"CPU Cores:    {psutil.cpu_count(logical=False)} physical / {psutil.cpu_count(logical=True)} logical")
    print(f"RAM Total:    {vm.total / (1024**3):.2f} GB (Available now: {vm.available / (1024**3):.2f} GB)")
    print(f"Disk Free:    {disk.free / (1024**3):.2f} GB")


def inspect_ptcg_engine() -> None:
    hr("2. PTCG-ENGINE REPOSITORY INSPECTION")
    if not ENGINE_DIR.exists():
        print("ERROR: external/ptcg-engine not found.")
        return

    paths = []
    for p in sorted(ENGINE_DIR.rglob("*")):
        rel = p.relative_to(ENGINE_DIR)
        if ".git" in rel.parts or "__pycache__" in rel.parts:
            continue
        if len(rel.parts) <= 3:
            paths.append(str(rel) + ("/" if p.is_dir() else ""))
    print(f"Files/dirs (depth <= 3, showing up to 80 of {len(paths)}):")
    for item in paths[:80]:
        print("  ", item)

    pyproject = ENGINE_DIR / "pyproject.toml"
    if pyproject.exists():
        print("\n--- pyproject.toml ---")
        print(pyproject.read_text(encoding="utf-8", errors="replace")[:1500])

    print("\n--- Running ptcg-engine tests (if any) ---")
    res = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", str(ENGINE_DIR)],
        capture_output=True,
        text=True,
        timeout=120,
    )
    print(res.stdout[-1500:] if res.stdout else "(no stdout)")
    if res.stderr:
        print("STDERR:", res.stderr[-800:])
    print(f"Pytest exit code: {res.returncode}")

    sys.path.insert(0, str(ENGINE_DIR))
    if (ENGINE_DIR / "src").exists():
        sys.path.insert(0, str(ENGINE_DIR / "src"))
    found_pkgs = [m.name for m in pkgutil.iter_modules([str(ENGINE_DIR), str(ENGINE_DIR / "src")])]
    print(f"\nDetected importable modules in ptcg-engine: {found_pkgs}")


def inspect_tcgdex() -> None:
    hr("3. TCGDEX SDK & OFFLINE CACHE TEST")
    from tcgdexsdk import TCGdex, Query
    from tcgdexsdk.enums import Extension, Quality

    sdk = TCGdex("en")
    t0 = time.perf_counter()

    counts = {}
    sample_cards = []
    for mark in ["H", "I", "J"]:
        try:
            cards = sdk.card.listSync(Query().equal("regulationMark", mark))
            counts[mark] = len(cards) if cards else 0
            if cards and not sample_cards:
                sample_cards = cards[:10]
        except Exception as exc:
            counts[mark] = f"ERROR: {exc}"

    elapsed = time.perf_counter() - t0
    print(f"Regulation mark query time: {elapsed:.2f}s")
    print(f"Card counts by mark (English): {counts}")

    full_records = []
    img_bytes = 0
    t1 = time.perf_counter()
    for i, brief in enumerate(sample_cards):
        full = sdk.card.getSync(brief.id)
        full_records.append({
            "id": getattr(full, "id", None),
            "name": getattr(full, "name", None),
            "category": getattr(full, "category", None),
            "hp": getattr(full, "hp", None),
            "regulationMark": getattr(full, "regulationMark", None),
            "set_id": getattr(getattr(full, "set", None), "id", None),
            "set_name": getattr(getattr(full, "set", None), "name", None),
        })
        if i < 3 and getattr(full, "image", None):
            try:
                raw = full.get_image(Quality.LOW, Extension.WEBP)
                if raw:
                    img_path = CACHE_DIR / f"{full.id}.webp"
                    img_path.write_bytes(raw)
                    img_bytes += len(raw)
            except Exception as exc:
                print(f"  Image download note for {full.id}: {exc}")

    cache_file = CACHE_DIR / "sample_cards.json"
    cache_file.write_text(json.dumps(full_records, indent=2), encoding="utf-8")
    t_fetch = time.perf_counter() - t1

    print(f"Fetched & cached {len(full_records)} full cards + up to 3 WebP images in {t_fetch:.2f}s")
    print(f"Sample JSON size: {cache_file.stat().st_size / 1024:.1f} KB | Images total: {img_bytes / 1024:.1f} KB")
    if full_records:
        print("First cached card sample:", json.dumps(full_records[0], indent=2))


def report_memory() -> None:
    hr("4. PROCESS MEMORY FOOTPRINT")
    rss_mb = psutil.Process(os.getpid()).memory_info().rss / (1024**2)
    print(f"Peak/Current Python RSS: {rss_mb:.1f} MB")


if __name__ == "__main__":
    check_system()
    inspect_ptcg_engine()
    inspect_tcgdex()
    report_memory()
