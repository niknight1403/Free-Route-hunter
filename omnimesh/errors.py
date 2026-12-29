"""Fehlertypen des OmniMesh-Moduls (bewusst flach und stdlib-only)."""

from __future__ import annotations


class OmniMeshError(Exception):
    """Basisklasse aller Modulfehler."""


class PolicyError(OmniMeshError):
    """Eine Route oder ein Payload verletzt die Routing-/Trust-Politik."""


class RouteConfigError(OmniMeshError):
    """Die Routen-Registry ist ungueltig."""


class TransportError(OmniMeshError):
    """Transportfehler (Netzwerk, Timeout, abgebrochener Stream)."""


class RetryableTransportError(TransportError):
    """Transportfehler, der laut Politik erneut versucht werden darf."""


class SecurityPolicyError(OmniMeshError, ValueError):
    """Policy-Verstoss in der Security-Schicht (Secrets, Schema, Replay)."""
