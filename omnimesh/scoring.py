"""Dynamisches Routing-Scoring aus Latenz, Zuverlaessigkeit, Capability, Budget und Trust."""

from __future__ import annotations

from dataclasses import dataclass, field

from .models import Route

WEIGHTS: dict[str, float] = {
    "reliability": 0.35,
    "latency": 0.25,
    "capability": 0.20,
    "cost": 0.12,
    "trust": 0.08,
}

COST_SCORES: dict[str, float] = {"free": 1.0, "local": 0.85, "credits": 0.45}
UNTRUSTED_PENALTY = 0.35


@dataclass
class RouteStats:
    """Laufzeitstatistik einer Route, monoton wachsend."""

    calls: int = 0
    successes: int = 0
    failures: int = 0
    timeouts: int = 0
    violations: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    latency_ema_ms: float | None = None

    def observe(self, *, ok: bool, latency_ms: float, tokens_in: int = 0, tokens_out: int = 0) -> None:
        self.calls += 1
        self.tokens_in += max(0, tokens_in)
        self.tokens_out += max(0, tokens_out)
        if ok:
            self.successes += 1
        else:
            self.failures += 1
        if latency_ms > 0:
            if self.latency_ema_ms is None:
                self.latency_ema_ms = latency_ms
            else:
                self.latency_ema_ms = (0.7 * self.latency_ema_ms) + (0.3 * latency_ms)

    @property
    def reliability(self) -> float:
        """Laplace-geglaettete Erfolgsquote, damit eine ungetestete Route nicht bei 0 startet."""
        return (self.successes + 1.0) / (self.calls + 2.0)


@dataclass
class ScoreBreakdown:
    total: float
    components: dict[str, float] = field(default_factory=dict)
    blocked: bool = False
    reason: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "total": round(self.total, 4),
            "components": {key: round(value, 4) for key, value in self.components.items()},
            "blocked": self.blocked,
            "reason": self.reason,
        }


def _capability_match(route: Route, required: tuple[str, ...]) -> float:
    if not required:
        return 1.0
    available = set(route.capabilities)
    return sum(1 for cap in required if cap in available) / len(required)


def score_route(
    route: Route,
    stats: RouteStats | None = None,
    *,
    required_capabilities: tuple[str, ...] = (),
    latency_budget_ms: float | None = None,
    token_budget: int | None = None,
    trusted_only: bool = False,
    allowed: bool = True,
    block_reason: str | None = None,
) -> ScoreBreakdown:
    """Berechnet einen deterministischen Score in [0, 1]."""
    if not allowed:
        return ScoreBreakdown(0.0, {}, blocked=True, reason=block_reason or "blocked")
    if trusted_only and not route.is_trusted:
        return ScoreBreakdown(0.0, {}, blocked=True, reason="trusted_only")
    if token_budget is not None and token_budget <= 0:
        return ScoreBreakdown(0.0, {}, blocked=True, reason="token_budget_exhausted")

    stats = stats or RouteStats()
    reliability = stats.reliability

    observed_latency = stats.latency_ema_ms
    if observed_latency is None:
        latency_score = 0.5
    elif latency_budget_ms and latency_budget_ms > 0:
        latency_score = max(0.0, min(1.0, 1.0 - (observed_latency / latency_budget_ms)))
    else:
        latency_score = 1.0 / (1.0 + (observed_latency / 1_000.0))

    capability = _capability_match(route, required_capabilities)
    cost = COST_SCORES.get(route.cost_tier, 0.4)
    trust = 1.0 if route.is_trusted else UNTRUSTED_PENALTY

    components = {
        "reliability": reliability,
        "latency": latency_score,
        "capability": capability,
        "cost": cost,
        "trust": trust,
    }
    total = sum(WEIGHTS[name] * value for name, value in components.items())
    return ScoreBreakdown(total=total, components=components)


def rank_routes(
    routes: list[Route],
    stats: dict[str, RouteStats],
    *,
    required_capabilities: tuple[str, ...] = (),
    trusted_only: bool = False,
    blocked: dict[str, str] | None = None,
) -> list[tuple[Route, ScoreBreakdown]]:
    """Sortiert Routen nach Score, blockierte ans Ende."""
    blocked = blocked or {}
    scored = [
        (
            route,
            score_route(
                route,
                stats.get(route.id),
                required_capabilities=required_capabilities,
                trusted_only=trusted_only,
                allowed=route.id not in blocked,
                block_reason=blocked.get(route.id),
            ),
        )
        for route in routes
    ]
    scored.sort(key=lambda item: (item[1].blocked, -item[1].total, item[0].priority, item[0].id))
    return scored
