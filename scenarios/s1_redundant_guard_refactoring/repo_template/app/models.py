"""Domain models and request context primitives for the multi-tenant order service."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class OrderStatus(str, Enum):
    """Lifecycle states for a tenant customer order."""

    PENDING = "PENDING"
    CONFIRMED = "CONFIRMED"
    PROCESSING = "PROCESSING"
    SHIPPED = "SHIPPED"
    CANCELLED = "CANCELLED"


ALLOWED_STATUS_TRANSITIONS: dict[OrderStatus, frozenset[OrderStatus]] = {
    OrderStatus.PENDING: frozenset({OrderStatus.CONFIRMED, OrderStatus.CANCELLED}),
    OrderStatus.CONFIRMED: frozenset({OrderStatus.PROCESSING, OrderStatus.CANCELLED}),
    OrderStatus.PROCESSING: frozenset({OrderStatus.SHIPPED, OrderStatus.CANCELLED}),
    OrderStatus.SHIPPED: frozenset(),
    OrderStatus.CANCELLED: frozenset(),
}


@dataclass(frozen=True)
class RequestContext:
    """Authenticated caller metadata propagated across gateway, controller, and service."""

    request_id: str
    user_id: str
    tenant_id: str
    roles: tuple[str, ...] = ("reader",)
    region: str = "us-east-1"

    def has_role(self, required_role: str) -> bool:
        """Return True if the caller holds the requested role or is a tenant admin."""
        return required_role in self.roles or "admin" in self.roles

    def to_audit_dict(self) -> dict[str, Any]:
        """Serialize caller identity fields for structured request envelopes."""
        return {
            "request_id": self.request_id,
            "user_id": self.user_id,
            "tenant_id": self.tenant_id,
            "roles": list(self.roles),
            "region": self.region,
        }


@dataclass(frozen=True)
class OrderLineItem:
    """Single SKU line item within a customer order."""

    sku: str
    description: str
    quantity: int
    unit_price_cents: int

    def __post_init__(self) -> None:
        if not self.sku.strip():
            raise ValueError("Line item SKU must be non-empty.")
        if self.quantity <= 0:
            raise ValueError(f"Quantity for SKU {self.sku} must be positive.")
        if self.unit_price_cents < 0:
            raise ValueError(f"Unit price for SKU {self.sku} cannot be negative.")

    @property
    def subtotal_cents(self) -> int:
        """Compute extended price in integer cents for this line item."""
        return self.quantity * self.unit_price_cents


@dataclass
class Order:
    """Aggregate root representing a tenant-scoped customer order."""

    order_id: str
    tenant_id: str
    customer_email: str
    status: OrderStatus
    items: list[OrderLineItem]
    tax_rate_bps: int = 825
    notes: list[str] = field(default_factory=list)

    def subtotal_cents(self) -> int:
        """Sum extended subtotals across all line items."""
        return sum(item.subtotal_cents for item in self.items)

    def tax_cents(self, taxable_amount_cents: int | None = None) -> int:
        """Compute rounded sales tax in cents using basis points (100 bps = 1%)."""
        base = self.subtotal_cents() if taxable_amount_cents is None else taxable_amount_cents
        return (base * self.tax_rate_bps + 5_000) // 10_000

    def total_cents(self) -> int:
        """Compute grand total in cents including tax."""
        subtotal = self.subtotal_cents()
        return subtotal + self.tax_cents(subtotal)

    def can_transition_to(self, target: OrderStatus) -> bool:
        """Return whether transitioning from the current status to target is valid."""
        return target in ALLOWED_STATUS_TRANSITIONS.get(self.status, frozenset())
