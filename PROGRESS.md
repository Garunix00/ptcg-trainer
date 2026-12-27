# PTCG Trainer - Project Progress

## Hardware Baseline
- OS: Windows 11 | Python 3.12.4
- CPU: Intel Core i3-1115G4 (2 physical cores / 4 logical threads)
- RAM: 8 GB total (~1.12 GB free with normal apps open) | Disk: ~74.4 GB free

## Stage 1 (Completed)
- Cloned `gemelom/ptcg-engine` into `external/ptcg-engine` (editable install).
- Patched Windows backslash module-import bug in `external/ptcg-engine/src/ptcg/core/card_registry.py`.
- Verified `ptcg-engine` test suite: 489/490 passing (1 cosmetic Windows terminal rendering test).
- Measured baseline speed on Dragapult ex mirror:
  - 8.28 games/sec (1,836 steps/sec, 0.545 ms/step, 0 crashes in 30 games).
  - Memory: 29.5 MB -> 57.9 MB RSS.
  - State pickle roundtrip: 2.53 ms (46.5 KB); full env deepcopy blocked by generator loop.
- Verified TCGdex English H/I/J counts: H=1,303, I=1,281, J=797 (3,381 total, ~55.5 MB low-res WebP images).
- Active Standard baseline verified: H, I, J (2026-27 season). Post-H rotation = Forecast only.

## Next: Stage 2 (Awaiting Approval)
- True H-I-J Standard format config + post-H forecast config + unreleased Flowing Fists overlay.
- Mega Lucario ex vs. Dragapult ex (full H-I-J card implementations + 3-prize Mega KO tests).
- Rule-based AI + Stage 2 Coach (Prize-Map Graph Analyzer + Opponent Threat/Outs Estimator).
