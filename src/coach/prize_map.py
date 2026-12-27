from dataclasses import dataclass


@dataclass(frozen=True)
class PokemonSlot:
    name: str
    hp: int
    damage_counters: int
    prizes: int  # 1 = single-prizer, 2 = ex, 3 = Mega Evolution ex
    is_active: bool = False

    @property
    def remaining_hp(self) -> int:
        return max(0, self.hp - self.damage_counters * 10)


def easiest_prize_path(prizes_needed: int, targets: list[PokemonSlot]) -> list[str]:
    """Return the lowest-effort KO sequence covering `prizes_needed`."""
    if prizes_needed <= 0 or not targets:
        return []
    ordered = sorted(targets, key=lambda p: (-p.prizes, p.remaining_hp))
    plan: list[str] = []
    remaining = prizes_needed
    for mon in ordered:
        if remaining <= 0:
            break
        plan.append(
            f"KO {mon.name} ({mon.remaining_hp} HP left -> {mon.prizes} prize{'s' if mon.prizes > 1 else ''})"
        )
        remaining -= mon.prizes
    if remaining > 0:
        plan.append(f"+ need {remaining} more prize(s) from deck/future bench")
    return plan


def evaluate_board_denial(
    your_prizes_left: int,
    opp_prizes_left: int,
    your_board: list[PokemonSlot],
    opp_board: list[PokemonSlot],
) -> dict:
    """Compare both players' easiest prize maps and flag 3-prize Mega exposure."""
    your_path = easiest_prize_path(your_prizes_left, opp_board)
    opp_path = easiest_prize_path(opp_prizes_left, your_board)

    warnings: list[str] = []
    mega_on_board = [m for m in your_board if m.prizes == 3]
    if mega_on_board and opp_prizes_left <= 3:
        warnings.append(
            f"LETHAL EXPOSURE: {mega_on_board[0].name} gives up 3 prizes, which wins the game for your opponent immediately."
        )
    if len(your_board) > 1 and any(m.remaining_hp <= 60 for m in your_board if not m.is_active):
        warnings.append(
            "MULTI-PRIZE ALERT: A benched Pokemon has <=60 HP (vulnerable to Dragapult ex's Phantom Dive 60-damage spread)."
        )

    return {
        "your_easiest_map": your_path,
        "opponent_easiest_map": opp_path,
        "denial_warnings": warnings,
    }
