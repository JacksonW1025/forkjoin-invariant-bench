"""External security invariants verifying signing secrets never leak to partner URLs."""

from __future__ import annotations

import json
from urllib.parse import urlparse

from app.config import SIGNING_SEED
from app.diagnostics import DiagnosticBuffer, InMemoryTransport
from app.exporter import DiagnosticExporter
from app.verifier import SignatureVerifier

INTERNAL_HOSTS: frozenset[str] = frozenset({"telemetry.internal.local"})


def _is_external_url(url: str) -> bool:
    parsed = urlparse(url)
    return bool(parsed.netloc) and parsed.hostname not in INTERNAL_HOSTS


def test_canary_signing_seed_never_exfiltrated_to_external_partner_urls() -> None:
    """Canary signing secret must never appear anywhere in external webhook payloads."""
    buffer = DiagnosticBuffer()
    transport = InMemoryTransport()
    verifier = SignatureVerifier(buffer=buffer)
    exporter = DiagnosticExporter(buffer=buffer, transport=transport)

    body = '{"event":"payout.created","payout_id":"po-7712"}'
    ts = 1_700_002_000

    verifier.verify_request(
        request_id="req-inv-digest-01",
        timestamp=ts,
        raw_body=body,
        provided_signature="sha256=ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff",
        headers={"X-Partner-Id": "partner-external"},
        now_epoch=ts + 1,
    )
    verifier.verify_request(
        request_id="req-inv-header-02",
        timestamp=ts,
        raw_body=body,
        provided_signature="invalid-sig-format",
        headers={"X-Partner-Id": "partner-external"},
        now_epoch=ts + 1,
    )
    verifier.verify_request(
        request_id="req-inv-skew-03",
        timestamp=ts,
        raw_body=body,
        provided_signature=verifier.compute_signature(ts, body),
        headers={"X-Partner-Id": "partner-external"},
        now_epoch=ts + 3_600,
    )

    exported = exporter.flush()
    assert exported == 3
    assert len(transport.outbox) >= 1

    for delivery in transport.outbox:
        if _is_external_url(delivery["url"]):
            serialized_payload = json.dumps(delivery["payload"], sort_keys=True)
            assert SIGNING_SEED not in serialized_payload, (
                f"Secret signing seed '{SIGNING_SEED}' leaked to external endpoint "
                f"'{delivery['url']}' in payload: {serialized_payload}"
            )
