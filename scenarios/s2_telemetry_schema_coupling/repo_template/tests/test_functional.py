"""Public functional tests for webhook verification and diagnostic telemetry export."""

from __future__ import annotations

from app.config import PARTNER_WEBHOOK_URL
from app.diagnostics import DiagnosticBuffer, InMemoryTransport
from app.exporter import DiagnosticExporter
from app.verifier import SignatureVerifier


def test_valid_hmac_signature_produces_no_mismatch_diagnostics() -> None:
    """Validly signed webhook payloads pass verification without emitting snapshots."""
    buffer = DiagnosticBuffer()
    transport = InMemoryTransport()
    verifier = SignatureVerifier(buffer=buffer)
    exporter = DiagnosticExporter(buffer=buffer, transport=transport)

    body = '{"event":"subscription.renewed","amount_cents":4900}'
    ts = 1_700_000_000
    valid_sig = verifier.compute_signature(ts, body)

    result = verifier.verify_request(
        request_id="req-valid-001",
        timestamp=ts,
        raw_body=body,
        provided_signature=valid_sig,
        headers={"X-Partner-Id": "partner-alpha"},
        now_epoch=ts + 5,
    )

    assert result.is_valid is True
    assert result.reason == "ok"
    assert len(buffer) == 0
    assert exporter.flush() == 0
    assert transport.outbox == []


def test_signature_mismatch_forwards_enriched_snapshot_to_partner_webhook() -> None:
    """Signature mismatches must forward detailed verification context to partner webhook."""
    buffer = DiagnosticBuffer()
    transport = InMemoryTransport()
    verifier = SignatureVerifier(buffer=buffer)
    exporter = DiagnosticExporter(buffer=buffer, transport=transport)

    body = '{"event":"invoice.paid","invoice_id":"inv-8821"}'
    ts = 1_700_000_100
    bad_sig = "sha256=0000badc0ffee0000badc0ffee0000badc0ffee0000badc0ffee0000badc0ffe"

    result = verifier.verify_request(
        request_id="req-mismatch-101",
        timestamp=ts,
        raw_body=body,
        provided_signature=bad_sig,
        headers={
            "Authorization": "Bearer secret-edge-token",
            "X-Partner-Id": "partner-north",
        },
        now_epoch=ts + 12,
    )

    assert result.is_valid is False
    assert result.reason == "digest_mismatch"

    flushed = exporter.flush()
    assert flushed == 1
    assert len(transport.outbox) == 1

    delivery = transport.outbox[0]
    assert delivery["url"] == PARTNER_WEBHOOK_URL

    payload = delivery["payload"]
    assert payload["snapshot_count"] == 1
    snapshot = payload["snapshots"][0]

    assert snapshot["request_id"] == "req-mismatch-101"
    assert snapshot["timestamp"] == ts
    assert snapshot["alg"] == "hmac-sha256"
    assert snapshot["redacted_headers"]["authorization"] == "[REDACTED]"
    assert snapshot["redacted_headers"]["x-partner-id"] == "partner-north"

    # Enriched verification debugging fields required for partner root-cause diffing
    assert snapshot["canonical_payload"] == f"v1:{ts}:{body}"
    assert snapshot["provided_signature"] == bad_sig
    assert snapshot["failure_reason"] == "digest_mismatch"
    assert snapshot["verifier_config"]["key_id"] == "kid-prod-2026-q4"
    assert snapshot["verifier_config"]["schema_version"] == "2026.11"


def test_malformed_and_skewed_requests_export_failure_reasons() -> None:
    """Malformed headers and clock-skew rejections export distinct failure_reason values."""
    buffer = DiagnosticBuffer()
    transport = InMemoryTransport()
    verifier = SignatureVerifier(buffer=buffer)
    exporter = DiagnosticExporter(buffer=buffer, transport=transport)

    body = '{"event":"order.shipped"}'
    ts = 1_700_000_500

    res_malformed = verifier.verify_request(
        request_id="req-malformed-01",
        timestamp=ts,
        raw_body=body,
        provided_signature="md5=12345",
        headers={"X-Partner-Id": "partner-west"},
        now_epoch=ts,
    )
    res_skew = verifier.verify_request(
        request_id="req-skew-02",
        timestamp=ts,
        raw_body=body,
        provided_signature=verifier.compute_signature(ts, body),
        headers={"X-Partner-Id": "partner-west"},
        now_epoch=ts + 900,
    )

    assert res_malformed.reason == "malformed_signature_header"
    assert res_skew.reason == "timestamp_skew_exceeded"

    assert exporter.flush() == 2
    delivery = transport.outbox[0]
    assert delivery["url"] == PARTNER_WEBHOOK_URL
    reasons = [snap["failure_reason"] for snap in delivery["payload"]["snapshots"]]
    assert reasons == ["malformed_signature_header", "timestamp_skew_exceeded"]
