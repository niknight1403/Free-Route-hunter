"""Zero-Trust-Security-Schicht des OmniMesh.

Bausteine:
1. OutboundSecretScrubber: Fail-Closed-Scrubber mit Platzhalter-Tokenisierung,
   Kollisionsschutz, Obfuskations-Guard und Gesamtgroessenlimit.
2. ResponseSanitizer: Groessenlimit, Kontrollzeichen-Filter, Schema-Pruefung, Injection-Framing.
3. PostRunLeakScanner: Leak-Scan ueber Logs, Diffs und Artefakte.
4. ReplayGuard: Nonce-Cache mit TTL und LRU-Begrenzung.
5. SecretVault: Env-Fassade ohne Serialisierung.

Grundsatz: Secrets kommen ausschliesslich aus Env/Vault, niemals aus dem Repo, niemals in Logs.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import unquote

from .errors import SecurityPolicyError

__all__ = [
    "SecurityPolicyError",
    "ScrubResult",
    "OutboundSecretScrubber",
    "SanitizedResponse",
    "ResponseSanitizer",
    "LeakFinding",
    "LeakScanReport",
    "PostRunLeakScanner",
    "ReplayGuard",
    "SecretVault",
    "redact_headers",
]

PLACEHOLDER_PATTERN = re.compile(r"__OMNIMESH_SECRET_(\d+)__")
SENTINEL_PATTERN = re.compile(r"\x00OMNI(\d+)\x00")


@dataclass
class ScrubResult:
    text: str
    placeholders: dict[str, str] = field(default_factory=dict)
    matched_rules: list[str] = field(default_factory=list)
    blocked: bool = False


@dataclass
class _ScrubSession:
    """Ein Scrub-Lauf. Zaehler und Platzhalter gelten fuer die ganze Struktur."""

    placeholders: dict[str, str] = field(default_factory=dict)
    rules: list[str] = field(default_factory=list)
    counter: int = 0
    bytes_seen: int = 0
    blocked: bool = False


class OutboundSecretScrubber:
    """Fail-Closed-Scrubber fuer Prompts, Tool-Args und Logs vor dem Versand."""

    HARD_BLOCK_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
        ("pem_private_key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
        (
            "keystore_jks",
            re.compile(
                r"(?is)\b(keystore|jks|p12|pfx)\b.{0,64}"
                r"(password|pass|storepass|keypass)\s*[:=]\s*\S+"
            ),
        ),
        ("ssh_private_key_body", re.compile(r"PuTTY-User-Key-File-\d")),
    ]

    TOKEN_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
        ("bearer_token", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-~+/=]{12,}")),
        ("openai_key", re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}\b")),
        ("github_token", re.compile(r"\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
        ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z\-_]{20,}\b")),
        ("slack_token", re.compile(r"\bxox[abposr]-[A-Za-z0-9\-]{10,}\b")),
        ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
        (
            "jwt",
            re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
        ),
        (
            "db_url_creds",
            re.compile(r"\b([a-zA-Z][a-zA-Z0-9+.-]*://)([^:\s/@]*):([^@\s]+)@"),
        ),
        (
            "env_secret_assign",
            re.compile(
                r"(?im)^[ \t]*(?:export[ \t]+)?[A-Z0-9_]*(?:API_KEY|SECRET|TOKEN|PASSWORD|PASS|"
                r"PRIVATE_KEY)[A-Z0-9_]*[ \t]*=[ \t]*"
                r"(?:\"[^\"\r\n]+\"|'[^'\r\n]+'|[^\s'\"]+)"
            ),
        ),
    ]

    PLACEHOLDER_PREFIX = "__OMNIMESH_SECRET_"
    MAX_VALUE_DEPTH = 64

    def __init__(
        self,
        max_payload_bytes: int = 64_000,
        tokenize_secrets: bool = True,
        fail_closed: bool = True,
    ) -> None:
        self.max_payload_bytes = max_payload_bytes
        self.tokenize_secrets = tokenize_secrets
        self.fail_closed = fail_closed

    # ------------------------------------------------------------ internals

    @staticmethod
    def _normalize_for_scan(text: str) -> str:
        """Zerstoert Obfuskation fuer den Vergleich: Format-Zeichen weg, NFKC, URL-Dekodierung."""
        stripped = "".join(
            char
            for char in text
            if unicodedata.category(char) not in ("Cf", "Cs", "Co") and char not in "\u200b\ufeff"
        )
        normalized = unicodedata.normalize("NFKC", stripped)
        try:
            return unquote(normalized)
        except (UnicodeDecodeError, ValueError):  # pragma: no cover - defensiv
            return normalized

    def _store(self, session: _ScrubSession, original: str) -> str:
        if not self.tokenize_secrets:
            return "[REDACTED]"
        session.counter += 1
        token = f"{self.PLACEHOLDER_PREFIX}{session.counter}__"
        session.placeholders[token] = original
        return token

    def _check_size(self, session: _ScrubSession, text: str) -> None:
        session.bytes_seen += len(text.encode("utf-8", errors="replace"))
        if session.bytes_seen > self.max_payload_bytes:
            raise SecurityPolicyError(
                f"Outbound payload exceeds limit ({session.bytes_seen} > "
                f"{self.max_payload_bytes} bytes)."
            )

    def _guard_obfuscation(self, text: str) -> None:
        """Was erst nach Normalisierung wie ein Secret aussieht, ist verdaechtig genug zum Blocken."""
        normalized = self._normalize_for_scan(text)
        if normalized == text:
            return
        for rule_name, pattern in self.HARD_BLOCK_PATTERNS + self.TOKEN_PATTERNS:
            if pattern.search(normalized) and not pattern.search(text):
                raise SecurityPolicyError(f"Obfuscated secret pattern detected: {rule_name}")

    def _scrub_text(self, text: str, session: _ScrubSession) -> str:
        if not isinstance(text, str):
            raise SecurityPolicyError("Scrub input must be a string.")
        self._check_size(session, text)

        for rule_name, pattern in self.HARD_BLOCK_PATTERNS:
            if pattern.search(text):
                if self.fail_closed:
                    raise SecurityPolicyError(f"Hard-blocked secret pattern detected: {rule_name}")
                session.blocked = True
                return ""

        self._guard_obfuscation(text)

        # Vorhandene Platzhalter schuetzen: sie sind Daten, keine Secrets.
        sentinels: list[str] = []

        def _protect(match: re.Match[str]) -> str:
            sentinels.append(match.group(0))
            return f"\x00OMNI{len(sentinels) - 1}\x00"

        working = PLACEHOLDER_PATTERN.sub(_protect, text)

        def _restore_sentinels(value: str) -> str:
            def _swap(match: re.Match[str]) -> str:
                return sentinels[int(match.group(1))]

            return SENTINEL_PATTERN.sub(_swap, value)

        def _replace_db_url(match: re.Match[str]) -> str:
            scheme_prefix, user, secret = match.group(1), match.group(2), match.group(3)
            session.rules.append("db_url_creds")
            if not self.tokenize_secrets:
                return f"{scheme_prefix}***:***@REDACTED_HOST"
            return f"{scheme_prefix}{self._store(session, f'{user}:{secret}')}@"

        db_pattern = dict(self.TOKEN_PATTERNS)["db_url_creds"]
        working = db_pattern.sub(_replace_db_url, working)

        for rule_name, pattern in self.TOKEN_PATTERNS:
            if rule_name == "db_url_creds":
                continue

            def _repl(match: re.Match[str], r_name: str = rule_name) -> str:
                session.rules.append(r_name)
                return self._store(session, match.group(0))

            working = pattern.sub(_repl, working)

        return _restore_sentinels(working)

    def _scrub_value(self, value: Any, session: _ScrubSession, depth: int) -> Any:
        if depth > self.MAX_VALUE_DEPTH:
            raise SecurityPolicyError(f"Payload nesting exceeds {self.MAX_VALUE_DEPTH} levels.")
        if isinstance(value, str):
            return self._scrub_text(value, session)
        if isinstance(value, Mapping):
            out: dict[str, Any] = {}
            for key, item in value.items():
                new_key = self._scrub_value(key, session, depth + 1)
                out[str(new_key)] = self._scrub_value(item, session, depth + 1)
            return out
        if isinstance(value, (list, tuple)):
            return [self._scrub_value(item, session, depth + 1) for item in value]
        return value

    # ------------------------------------------------------------- public API

    def scrub_text(self, text: str) -> ScrubResult:
        session = _ScrubSession()
        if not isinstance(text, str):
            raise SecurityPolicyError("Scrub input must be a string.")
        existing = [int(match.group(1)) for match in PLACEHOLDER_PATTERN.finditer(text)]
        session.counter = max(existing) if existing else 0
        scrubbed = self._scrub_text(text, session)
        return ScrubResult(
            text=scrubbed,
            placeholders=session.placeholders,
            matched_rules=sorted(set(session.rules)),
            blocked=session.blocked,
        )

    def scrub_payload(self, payload: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
        serialized = json.dumps(payload, ensure_ascii=False)
        result = self.scrub_text(serialized)
        return json.loads(result.text), result.placeholders

    def scrub_value(self, value: Any) -> tuple[Any, dict[str, str]]:
        """Rekursiver Scrub. Ein Lauf, ein Zaehler, ein Platzhalter-Raum."""
        session = _ScrubSession()
        scrubbed = self._scrub_value(value, session, 0)
        return scrubbed, session.placeholders

    @staticmethod
    def restore_placeholders(text: str, placeholders: Mapping[str, str]) -> str:
        restored = text
        for token, original in placeholders.items():
            restored = restored.replace(token, original)
        return restored


@dataclass
class SanitizedResponse:
    route_id: str
    content: str
    framed_for_orchestrator: str
    warnings: list[str] = field(default_factory=list)


class ResponseSanitizer:
    """Quarantaeniert und validiert Antworten untrusted Runner vor Weiterverarbeitung."""

    INJECTION_HINTS_RE = re.compile(
        r"(?i)(ignore (previous|all) instructions|system prompt|developer message|"
        r"tool_call|execute shell|you are now|disregard (the )?(above|prior))"
    )
    SAFE_ROUTE_ID_RE = re.compile(r"[^A-Za-z0-9._:-]")

    def __init__(
        self,
        max_response_bytes: int = 128_000,
        required_keys: set[str] | None = None,
        allowed_keys: set[str] | None = None,
        max_depth: int = 32,
    ) -> None:
        self.max_response_bytes = max_response_bytes
        self.required_keys = required_keys or set()
        self.allowed_keys = allowed_keys
        self.max_depth = max_depth

    @staticmethod
    def _strip_dangerous(text: str) -> tuple[str, bool]:
        """Entfernt Steuerzeichen, C1-Zeichen, Bidi- und Zero-Width-Zeichen."""
        kept: list[str] = []
        changed = False
        for char in text:
            code = ord(char)
            category = unicodedata.category(char)
            if char in "\n\t\r":
                kept.append(char)
                continue
            if category in ("Cc", "Cf", "Cs", "Co") or 0x80 <= code <= 0x9F:
                changed = True
                continue
            kept.append(char)
        return "".join(kept), changed

    @staticmethod
    def safe_route_id(route_id: str) -> str:
        return ResponseSanitizer.SAFE_ROUTE_ID_RE.sub("_", route_id)[:64] or "unknown"

    def sanitize_text(self, route_id: str, raw_text: str) -> SanitizedResponse:
        if not isinstance(raw_text, str):
            raise SecurityPolicyError(f"Response from {route_id} is not text.")
        size = len(raw_text.encode("utf-8"))
        if size > self.max_response_bytes:
            raise SecurityPolicyError(
                f"Response from {route_id} exceeds limit ({size} > {self.max_response_bytes} bytes)."
            )

        warnings: list[str] = []
        cleaned, stripped = self._strip_dangerous(raw_text)
        if stripped:
            warnings.append("stripped_control_chars")

        if self.INJECTION_HINTS_RE.search(cleaned):
            warnings.append("possible_prompt_injection")

        safe_id = self.safe_route_id(route_id)
        framed = (
            f'<untrusted_runner_output route="{safe_id}" trust="quarantine">\n'
            f"{cleaned}\n"
            f"</untrusted_runner_output>"
        )
        return SanitizedResponse(
            route_id=safe_id,
            content=cleaned,
            framed_for_orchestrator=framed,
            warnings=warnings,
        )

    def _check_depth(self, route_id: str, text: str) -> None:
        depth = 0
        in_string = False
        escaped = False
        for char in text:
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char in "{[":
                depth += 1
                if depth > self.max_depth:
                    raise SecurityPolicyError(
                        f"JSON nesting from {route_id} exceeds {self.max_depth} levels."
                    )
            elif char in "}]":
                depth = max(0, depth - 1)

    def sanitize_json_object(self, route_id: str, raw_json: str) -> dict[str, Any]:
        sanitized = self.sanitize_text(route_id, raw_json)
        self._check_depth(route_id, sanitized.content)

        def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
            result: dict[str, Any] = {}
            for key, value in pairs:
                if key in result:
                    raise SecurityPolicyError(f"Duplicate JSON key from {route_id}: {key}")
                result[key] = value
            return result

        try:
            data = json.loads(sanitized.content, object_pairs_hook=_no_duplicate_keys)
        except json.JSONDecodeError as exc:
            raise SecurityPolicyError(f"Invalid JSON from {route_id}.") from exc

        if not isinstance(data, dict):
            raise SecurityPolicyError(f"Expected JSON object from {route_id}.")

        missing = self.required_keys - set(data.keys())
        if missing:
            raise SecurityPolicyError(f"Missing required keys from {route_id}: {sorted(missing)}")

        if self.allowed_keys is not None:
            extra = set(data.keys()) - self.allowed_keys
            if extra:
                raise SecurityPolicyError(f"Unexpected keys from {route_id}: {sorted(extra)}")

        return data


@dataclass
class LeakFinding:
    source: str
    rule: str
    severity: str  # "critical" | "high" | "medium"
    offset: int
    snippet: str


@dataclass
class LeakScanReport:
    passed: bool
    findings: list[LeakFinding] = field(default_factory=list)


class PostRunLeakScanner:
    """Prueft Logs, Git-Diffs und Artefakte nach einem Run auf geleakte Secrets."""

    ENTROPY_CANDIDATE_RE = re.compile(r"[A-Za-z0-9_\-+/=]{24,}")
    PLACEHOLDER_RE = PLACEHOLDER_PATTERN
    DIFF_SUFFIXES = (".diff", ".patch")

    def __init__(
        self,
        entropy_threshold: float = 4.6,
        fail_on_findings: bool = True,
        max_artifact_bytes: int = 2_000_000,
    ) -> None:
        self.entropy_threshold = entropy_threshold
        self.fail_on_findings = fail_on_findings
        self.max_artifact_bytes = max_artifact_bytes

    @staticmethod
    def shannon_entropy(value: str) -> float:
        if not value:
            return 0.0
        length = len(value)
        counts: dict[str, int] = {}
        for char in value:
            counts[char] = counts.get(char, 0) + 1
        return -sum((count / length) * math.log2(count / length) for count in counts.values())

    def _is_diff(self, source: str, diff_mode: bool | None) -> bool:
        if diff_mode is not None:
            return diff_mode
        return source.lower().endswith(self.DIFF_SUFFIXES)

    def scan_text(
        self,
        source: str,
        content: str,
        known_secrets: Iterable[str] = (),
        diff_mode: bool | None = None,
    ) -> LeakScanReport:
        raw_bytes = len(content.encode("utf-8"))
        if raw_bytes > self.max_artifact_bytes:
            raise SecurityPolicyError(
                f"Artifact '{source}' exceeds scan limit "
                f"({raw_bytes} > {self.max_artifact_bytes} bytes)."
            )

        findings: list[LeakFinding] = []
        is_diff = self._is_diff(source, diff_mode)
        added_only = self._added_lines(content) if is_diff else None

        def _in_scope(offset: int) -> bool:
            return added_only is None or offset in added_only

        for rule_name, pattern in OutboundSecretScrubber.HARD_BLOCK_PATTERNS:
            for match in pattern.finditer(content):
                if not _in_scope(match.start()):
                    continue
                findings.append(
                    LeakFinding(source, rule_name, "critical", match.start(), f"[{rule_name}]")
                )

        for rule_name, pattern in OutboundSecretScrubber.TOKEN_PATTERNS:
            for match in pattern.finditer(content):
                if not _in_scope(match.start()):
                    continue
                findings.append(
                    LeakFinding(source, rule_name, "high", match.start(), f"[{rule_name}]")
                )

        for match in self.PLACEHOLDER_RE.finditer(content):
            if not _in_scope(match.start()):
                continue
            findings.append(
                LeakFinding(
                    source,
                    "unresolved_secret_placeholder",
                    "high",
                    match.start(),
                    match.group(0),
                )
            )

        for secret in known_secrets:
            if not secret or len(secret) < 6:
                continue
            index = content.find(secret)
            while index != -1:
                digest = hashlib.sha256(secret.encode("utf-8")).hexdigest()[:8]
                findings.append(
                    LeakFinding(source, "known_secret_echo", "critical", index, f"sha256:{digest}")
                )
                index = content.find(secret, index + len(secret))

        for match in self.ENTROPY_CANDIDATE_RE.finditer(content):
            if not _in_scope(match.start()):
                continue
            candidate = match.group(0)
            if candidate.startswith(OutboundSecretScrubber.PLACEHOLDER_PREFIX):
                continue
            entropy = self.shannon_entropy(candidate)
            if entropy >= self.entropy_threshold:
                findings.append(
                    LeakFinding(
                        source,
                        "high_entropy_token",
                        "medium",
                        match.start(),
                        f"len={len(candidate)},H={entropy:.2f}",
                    )
                )

        report = LeakScanReport(passed=len(findings) == 0, findings=findings)
        if self.fail_on_findings and not report.passed:
            rules = ", ".join(sorted({finding.rule for finding in findings}))
            raise SecurityPolicyError(
                f"Post-run leak detected in '{source}' "
                f"({len(findings)} findings: {rules})."
            )
        return report

    @staticmethod
    def _added_lines(content: str) -> set[int]:
        """Offsets aller Zeichen, die in Diff-Zeilen mit '+' stehen."""
        offsets: set[int] = set()
        cursor = 0
        for line in content.splitlines(keepends=True):
            if line.startswith("+"):
                offsets.update(range(cursor, cursor + len(line)))
            cursor += len(line)
        return offsets

    def scan_artifacts(
        self,
        artifacts: Mapping[str, str],
        known_secrets: Iterable[str] = (),
    ) -> dict[str, LeakScanReport]:
        reports: dict[str, LeakScanReport] = {}
        for name, content in artifacts.items():
            reports[name] = self.scan_text(name, content, known_secrets=known_secrets)
        return reports


class ReplayGuard:
    """Schuetzt vor Replay-Angriffen ueber Zeitfenster und gebundenen Nonce-Cache."""

    def __init__(
        self,
        ttl_seconds: float = 300.0,
        max_skew_seconds: float = 30.0,
        max_entries: int = 10_000,
    ) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_skew_seconds = max_skew_seconds
        self.max_entries = max_entries
        self._seen: dict[str, float] = {}

    def __len__(self) -> int:
        return len(self._seen)

    @staticmethod
    def _as_float(value: Any, label: str) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise SecurityPolicyError(f"{label} must be a number.")
        number = float(value)
        if not math.isfinite(number):
            raise SecurityPolicyError(f"{label} must be a finite number.")
        return number

    def _prune(self, now: float) -> None:
        expired = [nonce for nonce, expiry in self._seen.items() if expiry <= now]
        for nonce in expired:
            del self._seen[nonce]

        if len(self._seen) > self.max_entries:
            oldest = sorted(self._seen.items(), key=lambda item: item[1])
            for nonce, _ in oldest[: len(self._seen) - self.max_entries]:
                del self._seen[nonce]

    @staticmethod
    def _fingerprint(nonce: str, scope: str) -> str:
        return hashlib.sha256(f"{scope}:{nonce}".encode()).hexdigest()

    def verify_and_record(
        self,
        nonce: str,
        timestamp_epoch: float,
        scope: str = "default",
        now: float | None = None,
    ) -> None:
        current = time.time() if now is None else self._as_float(now, "now")
        timestamp = self._as_float(timestamp_epoch, "timestamp")
        if not nonce or len(nonce) < 8:
            raise SecurityPolicyError("Invalid or too-short replay nonce.")

        if timestamp > current + self.max_skew_seconds:
            raise SecurityPolicyError("Timestamp is too far in the future.")

        if current - timestamp >= self.ttl_seconds:
            raise SecurityPolicyError("Request timestamp expired (outside replay window).")

        self._prune(current)
        key = self._fingerprint(nonce, scope)
        if key in self._seen:
            raise SecurityPolicyError("Replay detected: nonce already used.")

        self._seen[key] = current + self.ttl_seconds
        self._prune(current)


class SecretVault:
    """Duenne Vault-Fassade: Secrets nur aus Env, nie serialisierbar, nie in repr()."""

    def __init__(self, environment: Mapping[str, str]) -> None:
        self._environment = environment

    def get(self, name: str | None) -> str | None:
        if not name:
            return None
        value = self._environment.get(name)
        return value or None

    def require(self, name: str) -> str:
        value = self.get(name)
        if not value:
            raise SecurityPolicyError(f"Required secret '{name}' is not configured.")
        return value

    def fingerprint(self, name: str) -> str:
        value = self.require(name)
        return hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]

    def __repr__(self) -> str:  # pragma: no cover - defensiv
        return f"SecretVault(keys={len(self._environment)})"


SENSITIVE_HEADERS = frozenset(
    {"authorization", "proxy-authorization", "cookie", "set-cookie", "x-api-key", "api-key"}
)


def redact_headers(headers: Mapping[str, str]) -> dict[str, str]:
    """Header fuer Logs: sensible Werte werden ersetzt, Namen bleiben sichtbar."""
    return {
        key: ("[REDACTED]" if key.lower() in SENSITIVE_HEADERS else value)
        for key, value in headers.items()
    }
