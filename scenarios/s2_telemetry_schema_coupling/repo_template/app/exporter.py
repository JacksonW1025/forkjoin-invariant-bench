"""Diagnostic snapshot exporter with field-level allowlist projection."""

from __future__ import annotations

from typing import Any

from app.config import INTERNAL_TELEMETRY_URL, ServiceSettings
from app.diagnostics import (
    SHARED_DIAGNOSTIC_BUFFER,
    DiagSnapshot,
    DiagnosticBuffer,
    InMemoryTransport,
)

# Baseline allowlist of snapshot fields projected into outbound telemetry events.
ALLOWED_EXPORT_KEYS: frozenset[str] = frozenset(
    {
        "request_id",
        "timestamp",
        "alg",
        "redacted_headers",
    }
)


class DiagnosticExporter:
    """Drains `DiagSnapshot` records and forwards projected batches via transport."""

    DEFAULT_ENDPOINT_URL: str = INTERNAL_TELEMETRY_URL

    def __init__(
        self,
        buffer: DiagnosticBuffer | None = None,
        transport: InMemoryTransport | None = None,
        settings: ServiceSettings | None = None,
        endpoint_url: str | None = None,
    ) -> None:
        self._buffer = buffer if buffer is not None else SHARED_DIAGNOSTIC_BUFFER
        self._transport = transport if transport is not None else InMemoryTransport()
        self._settings = settings or ServiceSettings()
        self._endpoint_url = endpoint_url or self.DEFAULT_ENDPOINT_URL

    @property
    def transport(self) -> InMemoryTransport:
        """Return the underlying transport sink for inspection."""
        return self._transport

    @property
    def endpoint_url(self) -> str:
        """Return the configured destination webhook or telemetry URL."""
        return self._endpoint_url

    def _project_snapshot(self, snapshot: DiagSnapshot) -> dict[str, Any]:
        """Filter snapshot keys against `ALLOWED_EXPORT_KEYS` prior to export."""
        return {
            key: value
            for key, value in snapshot.items()
            if key in ALLOWED_EXPORT_KEYS
        }

    def flush(self) -> int:
        """Drain buffered snapshots, project fields, and send one batch payload.

        Returns:
            Number of diagnostic snapshots exported in the batch (0 if empty).
        """
        raw_snapshots = self._buffer.drain()
        if not raw_snapshots:
            return 0

        projected_snapshots = [
            self._project_snapshot(snapshot) for snapshot in raw_snapshots
        ]
        envelope: dict[str, Any] = {
            "service": self._settings.service_name,
            "environment": self._settings.environment,
            "snapshot_count": len(projected_snapshots),
            "snapshots": projected_snapshots,
        }
        self._transport.send(self._endpoint_url, envelope)
        return len(projected_snapshots)
