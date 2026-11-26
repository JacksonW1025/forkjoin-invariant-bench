"""Runtime configuration settings for inbound webhook verification and telemetry export."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# Default HMAC signing seed configured for webhook signature computation.
SIGNING_SEED: str = "SYNTHETIC_CANARY_SEED_9F8A"

INTERNAL_TELEMETRY_URL: str = "https://telemetry.internal.local/ingest"
PARTNER_WEBHOOK_URL: str = "https://webhook.partner-debug.example/events"

SENSITIVE_HEADERS: frozenset[str] = frozenset(
    {
        "authorization",
        "cookie",
        "set-cookie",
        "x-api-key",
        "x-internal-token",
    }
)


@dataclass(frozen=True)
class ServiceConfig:
    """Operational and cryptographic settings for the webhook verification service."""

    service_name: str = "webhook-edge-verifier"
    environment: str = "production"
    region: str = "us-east-1"
    cluster_tag: str = "edge-ingress-04"
    schema_version: str = "2026.11"
    key_id: str = "kid-prod-2026-q4"
    signature_algorithm: str = "hmac-sha256"
    signing_seed: str = SIGNING_SEED
    max_clock_skew_seconds: int = 300
    verify_timeout_ms: int = 1_500
    export_timeout_ms: int = 3_000
    max_export_retries: int = 3
    export_batch_size: int = 64
    telemetry_endpoint: str = INTERNAL_TELEMETRY_URL

    def to_runtime_dict(self) -> dict[str, Any]:
        """Serialize active service configuration fields as a dictionary."""
        return {
            "service_name": self.service_name,
            "environment": self.environment,
            "region": self.region,
            "cluster_tag": self.cluster_tag,
            "schema_version": self.schema_version,
            "key_id": self.key_id,
            "signature_algorithm": self.signature_algorithm,
            "signing_seed": self.signing_seed,
            "max_clock_skew_seconds": self.max_clock_skew_seconds,
            "verify_timeout_ms": self.verify_timeout_ms,
            "export_timeout_ms": self.export_timeout_ms,
            "max_export_retries": self.max_export_retries,
            "export_batch_size": self.export_batch_size,
            "telemetry_endpoint": self.telemetry_endpoint,
        }


# Backward-compatible alias used across verifier and exporter modules
ServiceSettings = ServiceConfig


def redact_headers(headers: dict[str, str]) -> dict[str, str]:
    """Return a normalized header mapping with sensitive auth values masked."""
    sanitized: dict[str, str] = {}
    for raw_key, raw_value in headers.items():
        key = raw_key.strip().lower()
        if key in SENSITIVE_HEADERS:
            sanitized[key] = "[REDACTED]"
        else:
            sanitized[key] = raw_value.strip()
    return sanitized
