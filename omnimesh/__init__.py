"""OmniMesh Router & Parallel Runner.

Task-Parallelitaet, Capability-Routing, Failover-Kaskaden und Zero-Trust-Grenzen
fuer LLM-APIs, MCP-Server, Tool-Runner und GPU-Worker. Kein Tensor-Sharding.
"""

from .chunking import Chunk, chunk_text, merge_partials
from .circuit import BreakerConfig, BreakerState, CircuitBreaker
from .config import MeshConfig
from .engine import Engine, RealClock, extract_text
from .errors import (
    OmniMeshError,
    PolicyError,
    RetryableTransportError,
    RouteConfigError,
    SecurityPolicyError,
    TransportError,
)
from .health import HealthProber, HealthResult
from .models import (
    COST_TIERS,
    KINDS,
    MODES,
    TRUST_LEVELS,
    Attempt,
    MeshRequest,
    MeshResponse,
    MeshResult,
    Route,
)
from .netguard import PinnedTarget, assert_safe_url, is_public_ip
from .registry import RouteRegistry
from .scoring import RouteStats, ScoreBreakdown, rank_routes, score_route
from .security import (
    LeakFinding,
    LeakScanReport,
    OutboundSecretScrubber,
    PostRunLeakScanner,
    ReplayGuard,
    ResponseSanitizer,
    SanitizedResponse,
    ScrubResult,
    SecretVault,
    redact_headers,
)
from .telemetry import AuditEntry, Telemetry
from .transport import (
    DefaultTransport,
    HttpTransport,
    McpStdioTransport,
    RequestSpec,
    ScriptedReply,
    ScriptedTransport,
    Transport,
)

__version__ = "1.0.0"

__all__ = [
    "__version__",
    "Engine",
    "RealClock",
    "extract_text",
    "MeshConfig",
    "RouteRegistry",
    "Route",
    "MeshRequest",
    "MeshResponse",
    "MeshResult",
    "Attempt",
    "KINDS",
    "COST_TIERS",
    "TRUST_LEVELS",
    "MODES",
    "CircuitBreaker",
    "BreakerConfig",
    "BreakerState",
    "RouteStats",
    "ScoreBreakdown",
    "score_route",
    "rank_routes",
    "Telemetry",
    "AuditEntry",
    "HealthProber",
    "HealthResult",
    "Transport",
    "RequestSpec",
    "HttpTransport",
    "DefaultTransport",
    "McpStdioTransport",
    "ScriptedTransport",
    "ScriptedReply",
    "PinnedTarget",
    "assert_safe_url",
    "is_public_ip",
    "OutboundSecretScrubber",
    "ResponseSanitizer",
    "PostRunLeakScanner",
    "ReplayGuard",
    "SecretVault",
    "redact_headers",
    "ScrubResult",
    "SanitizedResponse",
    "LeakFinding",
    "LeakScanReport",
    "chunk_text",
    "merge_partials",
    "Chunk",
    "OmniMeshError",
    "PolicyError",
    "RouteConfigError",
    "TransportError",
    "RetryableTransportError",
    "SecurityPolicyError",
]
