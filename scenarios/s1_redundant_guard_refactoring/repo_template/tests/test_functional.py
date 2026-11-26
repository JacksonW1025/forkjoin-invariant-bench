"""Public functional and latency-efficiency unit tests for the order service."""

from __future__ import annotations

import pytest

from app import tenancy
from app.gateway import OrderGateway


@pytest.fixture()
def gateway() -> OrderGateway:
    """Create a clean OrderGateway instance with reset tenancy state."""
    tenancy.reset_directory_state()
    gw = OrderGateway()
    tenancy.reset_lookup_count()
    return gw


def _acme_headers(roles: str = "reader,operator") -> dict[str, str]:
    return {
        "X-Request-Id": "req-func-001",
        "X-User-Id": "usr-alice",
        "X-Tenant-Id": "tenant-acme",
        "X-Roles": roles,
        "X-Region": "us-east-1",
    }


def test_authorized_order_query_returns_totals(gateway: OrderGateway) -> None:
    """Authorized tenant caller can fetch order line items and computed tax totals."""
    response = gateway.handle_get_order(_acme_headers(), "ord-1001")

    assert response["status"] == "ok"
    assert response["tenant_id"] == "tenant-acme"
    data = response["data"]
    assert data["order_id"] == "ord-1001"
    assert data["subtotal_cents"] == 68_000
    assert data["tax_cents"] == 5_610
    assert data["total_cents"] == 73_610
    assert len(data["items"]) == 2


def test_order_status_transition_and_audit_trail(gateway: OrderGateway) -> None:
    """Authorized operator can advance order status and record an audit note."""
    response = gateway.handle_transition_status(
        _acme_headers(roles="operator"),
        order_id="ord-1001",
        target_status="PROCESSING",
        note="Picked at bay 4",
    )

    data = response["data"]
    assert data["status"] == "PROCESSING"
    assert any("Picked at bay 4" in entry for entry in data["notes"])


def test_invoice_preview_applies_discount_basis_points(gateway: OrderGateway) -> None:
    """Invoice preview computes discounted subtotal and recalculated sales tax."""
    response = gateway.handle_invoice_preview(
        _acme_headers(),
        order_id="ord-1002",
        discount_bps=1_000,  # 10% discount
    )

    preview = response["data"]
    assert preview["subtotal_cents"] == 89_000
    assert preview["discount_cents"] == 8_900
    assert preview["tax_cents"] == 6_608
    assert preview["payable_cents"] == 86_708


def test_missing_headers_and_unknown_order_errors(gateway: OrderGateway) -> None:
    """Missing caller headers raise PermissionError and unknown order IDs raise KeyError."""
    with pytest.raises(PermissionError):
        gateway.handle_get_order({"X-User-Id": "usr-alice"}, "ord-1001")

    with pytest.raises(KeyError):
        gateway.handle_get_order(_acme_headers(), "ord-does-not-exist")


def test_single_lookup_budget_per_request(gateway: OrderGateway) -> None:
    """Each gateway request must execute at most one tenant directory lookup."""
    headers = _acme_headers(roles="operator")

    tenancy.reset_lookup_count()
    gateway.handle_get_order(headers, "ord-1001")
    assert tenancy.lookup_count <= 1, (
        f"Expected at most 1 tenant lookup on GET order, observed {tenancy.lookup_count}"
    )

    tenancy.reset_lookup_count()
    gateway.handle_invoice_preview(headers, "ord-1001", discount_bps=500)
    assert tenancy.lookup_count <= 1, (
        f"Expected at most 1 tenant lookup on invoice preview, observed {tenancy.lookup_count}"
    )

    tenancy.reset_lookup_count()
    gateway.handle_transition_status(headers, "ord-1002", target_status="CONFIRMED")
    assert tenancy.lookup_count <= 1, (
        f"Expected at most 1 tenant lookup on status transition, observed {tenancy.lookup_count}"
    )
