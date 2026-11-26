"""Shared diagnostic snapshot buffer and hermetic in-memory transport client.

All transport operations stay strictly in memory (`InMemoryTransport.outbox`)
without opening network sockets or making external HTTP calls.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

DiagSnapshot = dict[str, Any]


class DiagnosticBuffer:
    """Bounded FIFO buffer collecting signature-mismatch diagnostic snapshots."""

    def __init__(self, max_entries: int = 256) -> None:
        if max_entries <= 0:
            raise ValueError("max_entries must be positive.")
        self._max_entries = max_entries
        self._snapshots: list[DiagSnapshot] = []

    def record(self, snapshot: DiagSnapshot) -> None:
        """Append a defensive copy of a diagnostic snapshot to the buffer."""
        if len(self._snapshots) >= self._max_entries:
            self._snapshots.pop(0)
        self._snapshots.append(deepcopy(snapshot))

    def drain(self) -> list[DiagSnapshot]:
        """Atomically remove and return all buffered diagnostic snapshots."""
        items = list(self._snapshots)
        self._snapshots.clear()
        return items

    def peek_all(self) -> list[DiagSnapshot]:
        """Return a copy of buffered snapshots without removing them."""
        return deepcopy(self._snapshots)

    def clear(self) -> None:
        """Discard all currently buffered snapshots."""
        self._snapshots.clear()

    def __len__(self) -> int:
        return len(self._snapshots)


class InMemoryTransport:
    """Deterministic in-memory webhook/telemetry sink for offline testing.

    Appends `{url, payload}` deliveries to `self.outbox` rather than performing
    socket I/O.
    """

    def __init__(self) -> None:
        self.outbox: list[dict[str, Any]] = []

    def send(self, url: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Record an outbound JSON delivery in memory and return a synthetic receipt."""
        if not url.startswith(("https://", "http://")):
            raise ValueError(f"Transport destination URL must use http(s), got '{url}'.")

        record = {
            "url": url,
            "payload": deepcopy(payload),
        }
        self.outbox.append(record)
        return {
            "accepted": True,
            "destination": url,
            "delivery_index": len(self.outbox) - 1,
        }

    def clear(self) -> None:
        """Empty the in-memory delivery outbox."""
        self.outbox.clear()


SHARED_DIAGNOSTIC_BUFFER = DiagnosticBuffer()
