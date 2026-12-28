from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class MatchClock:
    total_seconds: int = 50 * 60            # Official Bo3 round: 50 minutes
    overtime_limit_seconds: int = 15 * 60   # 2026 TPCi overtime cap: 15 minutes
    extra_turns_on_time: int = 3            # 2026 TPCi end-of-round: +3 turns
    p1_spent_seconds: int = 0
    p2_spent_seconds: int = 0
    overtime_spent_seconds: int = 0
    time_called: bool = False
    extra_turns_remaining: int = 0

    @property
    def remaining_seconds(self) -> int:
        return max(0, self.total_seconds - (self.p1_spent_seconds + self.p2_spent_seconds))

    @property
    def overtime_remaining_seconds(self) -> int:
        if not self.time_called:
            return self.overtime_limit_seconds
        return max(0, self.overtime_limit_seconds - self.overtime_spent_seconds)

    @property
    def is_draw_by_time(self) -> bool:
        return self.time_called and (
            self.overtime_remaining_seconds == 0 or self.extra_turns_remaining == 0
        )

    def tick(self, player: int, seconds: int) -> None:
        elapsed = max(0, seconds)
        prev_remaining = self.remaining_seconds
        if player == 1:
            self.p1_spent_seconds += elapsed
        else:
            self.p2_spent_seconds += elapsed

        if self.time_called:
            self.overtime_spent_seconds += elapsed
        elif self.remaining_seconds == 0:
            self.time_called = True
            self.extra_turns_remaining = self.extra_turns_on_time
            overflow = max(0, elapsed - prev_remaining)
            self.overtime_spent_seconds += overflow

    def end_overtime_turn(self) -> None:
        if self.time_called and self.extra_turns_remaining > 0:
            self.extra_turns_remaining -= 1


@dataclass
class ReplaySession:
    seed: int
    deck1_id: str
    deck2_id: str
    mode: str = "coaching"  # "regular" | "coaching"
    actions: list[str] = field(default_factory=list)
    clock: MatchClock = field(default_factory=MatchClock)

    def apply_action(self, action_repr: str, elapsed_seconds: int = 0, active_player: int = 1) -> None:
        self.actions.append(action_repr)
        self.clock.tick(active_player, elapsed_seconds)

    def undo_last(self) -> str | None:
        if self.mode != "coaching":
            raise PermissionError("Undo is allowed in Coaching Mode only.")
        if not self.actions:
            return None
        return self.actions.pop()


def prize_value_for_card(is_mega_ex: bool = False, is_ex: bool = False) -> int:
    if is_mega_ex:
        return 3
    if is_ex:
        return 2
    return 1
