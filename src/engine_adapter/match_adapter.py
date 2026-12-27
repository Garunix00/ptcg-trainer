from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class MatchClock:
    total_seconds: int = 50 * 60  # Official Bo3 default: 50 minutes
    p1_spent_seconds: int = 0
    p2_spent_seconds: int = 0
    time_called: bool = False
    extra_turns_remaining: int = 0

    @property
    def remaining_seconds(self) -> int:
        return max(0, self.total_seconds - (self.p1_spent_seconds + self.p2_spent_seconds))

    def tick(self, player: int, seconds: int) -> None:
        if player == 1:
            self.p1_spent_seconds += max(0, seconds)
        else:
            self.p2_spent_seconds += max(0, seconds)
        if not self.time_called and self.remaining_seconds == 0:
            self.time_called = True
            self.extra_turns_remaining = 3  # Tie-breaker extra-turns placeholder (verify current TPCi Bo3 rules)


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
