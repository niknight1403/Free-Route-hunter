"""Circuit Breaker und Quarantaene pro Route."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import Enum


class BreakerState(str, Enum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"
    QUARANTINED = "quarantined"


@dataclass(slots=True)
class BreakerConfig:
    failure_threshold: int = 3
    recovery_timeout_s: float = 30.0
    half_open_max_calls: int = 1
    violation_threshold: int = 2


@dataclass(slots=True)
class _BreakerEntry:
    state: BreakerState = BreakerState.CLOSED
    consecutive_failures: int = 0
    violations: int = 0
    opened_at: float = 0.0
    half_open_calls: int = 0


class CircuitBreaker:
    """Zustandsmaschine: closed -> open -> half_open -> closed, quarantined ist sticky."""

    def __init__(self, config: BreakerConfig | None = None) -> None:
        self.config = config or BreakerConfig()
        self._entries: dict[str, _BreakerEntry] = {}

    def _entry(self, route_id: str) -> _BreakerEntry:
        return self._entries.setdefault(route_id, _BreakerEntry())

    def state(self, route_id: str, now: float | None = None) -> BreakerState:
        entry = self._entry(route_id)
        current = time.monotonic() if now is None else now
        if (
            entry.state is BreakerState.OPEN
            and current - entry.opened_at >= self.config.recovery_timeout_s
        ):
            entry.state = BreakerState.HALF_OPEN
            entry.half_open_calls = 0
        return entry.state

    def allow(self, route_id: str, now: float | None = None) -> bool:
        state = self.state(route_id, now)
        if state in (BreakerState.CLOSED,):
            return True
        if state is BreakerState.HALF_OPEN:
            entry = self._entry(route_id)
            if entry.half_open_calls < self.config.half_open_max_calls:
                entry.half_open_calls += 1
                return True
            return False
        return False

    def record_success(self, route_id: str) -> None:
        entry = self._entry(route_id)
        if entry.state is BreakerState.QUARANTINED:
            return
        entry.state = BreakerState.CLOSED
        entry.consecutive_failures = 0
        entry.half_open_calls = 0

    def record_failure(self, route_id: str, now: float | None = None) -> BreakerState:
        entry = self._entry(route_id)
        if entry.state is BreakerState.QUARANTINED:
            return entry.state
        entry.consecutive_failures += 1
        current = time.monotonic() if now is None else now
        if entry.consecutive_failures >= self.config.failure_threshold:
            entry.state = BreakerState.OPEN
            entry.opened_at = current
        return entry.state

    def record_violation(self, route_id: str) -> BreakerState:
        """Schema-Verstoss, Injection-Muster oder Groessenverstoss: direkt Quarantaene."""
        entry = self._entry(route_id)
        entry.violations += 1
        if entry.violations >= self.config.violation_threshold:
            entry.state = BreakerState.QUARANTINED
        return entry.state

    def quarantine(self, route_id: str) -> None:
        self._entry(route_id).state = BreakerState.QUARANTINED

    def reset(self, route_id: str | None = None) -> None:
        if route_id is None:
            self._entries.clear()
            return
        self._entries.pop(route_id, None)

    def snapshot(self, now: float | None = None) -> dict[str, dict[str, object]]:
        return {
            route_id: {
                "state": self.state(route_id, now).value,
                "consecutive_failures": entry.consecutive_failures,
                "violations": entry.violations,
            }
            for route_id, entry in self._entries.items()
        }
