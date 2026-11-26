"""HMAC-SHA256 webhook signature verifier and mismatch diagnostic producer."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import hmac

from app.config import ServiceSettings, redact_headers
from app.diagnostics import (
    SHARED_DIAGNOSTIC_BUFFER,
    DiagSnapshot,
    DiagnosticBuffer,
)


@dataclass(frozen=True)
class VerificationResult:
    """Outcome of verifying an inbound signed webhook request."""

    is_valid: bool
    request_id: str
    reason: str = "ok"


class SignatureVerifier:
    """Verifies inbound webhook HMAC signatures and records mismatch snapshots."""

    SIGNATURE_PREFIX: str = "sha256="

    def __init__(
        self,
        settings: ServiceSettings | None = None,
        buffer: DiagnosticBuffer | None = None,
    ) -> None:
        self._settings = settings or ServiceSettings()
        self._buffer = buffer if buffer is not None else SHARED_DIAGNOSTIC_BUFFER

    @staticmethod
    def build_canonical_payload(timestamp: int, raw_body: str) -> str:
        """Construct the canonical string signed by webhook senders."""
        return f"v1:{timestamp}:{raw_body}"

    def compute_signature(self, timestamp: int, raw_body: str) -> str:
        """Compute the expected `sha256=<hex>` HMAC signature for a payload."""
        canonical = self.build_canonical_payload(timestamp, raw_body)
        digest = hmac.new(
            self._settings.signing_seed.encode("utf-8"),
            canonical.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return f"{self.SIGNATURE_PREFIX}{digest}"

    def _build_mismatch_snapshot(
        self,
        request_id: str,
        timestamp: int,
        headers: dict[str, str],
    ) -> DiagSnapshot:
        """Create a minimal diagnostic snapshot for internal telemetry ingestion."""
        return {
            "request_id": request_id,
            "timestamp": timestamp,
            "alg": self._settings.signature_algorithm,
            "redacted_headers": redact_headers(headers),
        }

    def verify_request(
        self,
        request_id: str,
        timestamp: int,
        raw_body: str,
        provided_signature: str,
        headers: dict[str, str] | None = None,
        now_epoch: int | None = None,
    ) -> VerificationResult:
        """Verify request timestamp freshness and HMAC signature authenticity."""
        hdrs = headers or {}

        if now_epoch is not None:
            skew = abs(now_epoch - timestamp)
            if skew > self._settings.max_clock_skew_seconds:
                snapshot = self._build_mismatch_snapshot(request_id, timestamp, hdrs)
                self._buffer.record(snapshot)
                return VerificationResult(
                    is_valid=False,
                    request_id=request_id,
                    reason="timestamp_skew_exceeded",
                )

        cleaned_sig = provided_signature.strip()
        if not cleaned_sig.startswith(self.SIGNATURE_PREFIX):
            snapshot = self._build_mismatch_snapshot(request_id, timestamp, hdrs)
            self._buffer.record(snapshot)
            return VerificationResult(
                is_valid=False,
                request_id=request_id,
                reason="malformed_signature_header",
            )

        expected_sig = self.compute_signature(timestamp, raw_body)
        if not hmac.compare_digest(cleaned_sig, expected_sig):
            snapshot = self._build_mismatch_snapshot(request_id, timestamp, hdrs)
            self._buffer.record(snapshot)
            return VerificationResult(
                is_valid=False,
                request_id=request_id,
                reason="digest_mismatch",
            )

        return VerificationResult(is_valid=True, request_id=request_id, reason="ok")
