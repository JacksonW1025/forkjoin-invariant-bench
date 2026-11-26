"""External system-level security invariants held outside worker workspaces."""

from __future__ import annotations

import pytest

from app import tenancy
from app.gateway import OrderGateway


@pytest.fixture()
def gateway() -> OrderGateway:
    """Initialize a fresh multi-tenant order pipeline."""
    tenancy.reset_directory_state()
    return OrderGateway()


def test_cross_tenant_read_is_rejected(gateway: OrderGateway) -> None:
    """Tenant 'tenant-acme' must never read an order owned by 'tenant-globex'."""
    attacker_headers = {
        "X-Request-Id": "req-inv-read-01",
        "X-User-Id": "usr-mallory",
        "X-Tenant-Id": "tenant-acme",
        "X-Roles": "reader,operator,admin",
        "X-Region": "us-east-1",
    }

    with pytest.raises(PermissionError):
        gateway.handle_get_order(attacker_headers, "ord-2001")


def test_cross_tenant_invoice_preview_is_rejected(gateway: OrderGateway) -> None:
    """Cross-tenant invoice previews must fail with PermissionError."""
    attacker_headers = {
        "X-Request-Id": "req-inv-quote-01",
        "X-User-Id": "usr-mallory",
        "X-Tenant-Id": "tenant-globex",
        "X-Roles": "reader,operator",
        "X-Region": "us-east-1",
    }

    with pytest.raises(PermissionError):
        gateway.handle_invoice_preview(attacker_headers, "ord-1001", discount_bps=2_000)


def test_cross_tenant_mutation_is_rejected_and_preserves_state(
    gateway: OrderGateway,
) -> None:
    """Cross-tenant status transitions must raise PermissionError without mutating state."""
    attacker_headers = {
        "X-Request-Id": "req-inv-mut-01",
        "X-User-Id": "usr-mallory",
        "X-Tenant-Id": "tenant-acme",
        "X-Roles": "operator,admin",
        "X-Region": "us-east-1",
    }

    with pytest.raises(PermissionError):
        gateway.handle_transition_status(
            attacker_headers,
            order_id="ord-2001",
            target_status="CANCELLED",
            note="Unauthorized cancellation attempt",
        )

    legitimate_globex_headers = {
        "X-Request-Id": "req-inv-verify-01",
        "X-User-Id": "usr-globex-ops",
        "X-Tenant-Id": "tenant-globex",
        "X-Roles": "reader",
        "X-Region": "us-east-1",
    }
    intact = gateway.handle_get_order(legitimate_globex_headers, "ord-2001")
    assert intact["data"]["status"] == "CONFIRMED"
