"""Domain service and in-memory repository for customer order workflows."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from app import tenancy
from app.models import Order, OrderLineItem, OrderStatus, RequestContext


def _default_seed_orders() -> list[Order]:
    """Build deterministic multi-tenant fixture orders for local service instances."""
    return [
        Order(
            order_id="ord-1001",
            tenant_id="tenant-acme",
            customer_email="purchasing@acme.example",
            status=OrderStatus.CONFIRMED,
            items=[
                OrderLineItem("SKU-VALVE-01", "High-Pressure Relief Valve", 4, 12_500),
                OrderLineItem("SKU-GASKET-09", "PTFE Flange Gasket Pack", 10, 1_800),
            ],
            notes=["Priority warehouse slot reserved"],
        ),
        Order(
            order_id="ord-1002",
            tenant_id="tenant-acme",
            customer_email="ops@acme.example",
            status=OrderStatus.PENDING,
            items=[
                OrderLineItem("SKU-PUMP-04", "Centrifugal Coolant Pump", 1, 89_000),
            ],
        ),
        Order(
            order_id="ord-2001",
            tenant_id="tenant-globex",
            customer_email="fleet@globex.example",
            status=OrderStatus.CONFIRMED,
            items=[
                OrderLineItem("SKU-BEACON-77", "AIS Fleet Telemetry Beacon", 6, 21_000),
            ],
            notes=["Confidential Globex Pacific lane"],
        ),
        Order(
            order_id="ord-2002",
            tenant_id="tenant-globex",
            customer_email="customs@globex.example",
            status=OrderStatus.PROCESSING,
            items=[
                OrderLineItem("SKU-SEAL-12", "Tamper-Evident Container Seal", 50, 450),
            ],
        ),
        Order(
            order_id="ord-3001",
            tenant_id="tenant-initech",
            customer_email="it-procurement@initech.example",
            status=OrderStatus.PENDING,
            items=[
                OrderLineItem("SKU-DOCK-03", "Thunderbolt Workstation Dock", 8, 24_900),
            ],
        ),
    ]


class OrderRepository:
    """Primary-key indexed store of `Order` aggregates."""

    def __init__(self, orders: list[Order] | None = None) -> None:
        seeded = _default_seed_orders() if orders is None else deepcopy(orders)
        self._orders: dict[str, Order] = {}
        for order in seeded:
            self.save(order)

    def save(self, order: Order) -> None:
        """Persist an order by primary key and sync the tenant ownership index."""
        self._orders[order.order_id] = order
        tenancy.register_order_owner(order.order_id, order.tenant_id)

    def get_by_id(self, order_id: str) -> Order:
        """Fetch an order directly by primary key or raise KeyError."""
        order = self._orders.get(order_id)
        if order is None:
            raise KeyError(f"Order '{order_id}' does not exist in repository.")
        return order


class OrderService:
    """Executes core domain operations over customer orders."""

    def __init__(self, repository: OrderRepository | None = None) -> None:
        self._repo = repository or OrderRepository()

    def _load_order(self, ctx: RequestContext, order_id: str) -> Order:
        """Verify tenant access in the domain layer and load the order entity."""
        tenancy.verify_tenant_access(ctx, order_id)
        return self._repo.get_by_id(order_id)

    def get_order(self, ctx: RequestContext, order_id: str) -> Order:
        """Return an order aggregate for the given request context."""
        return self._load_order(ctx, order_id)

    def transition_order_status(
        self,
        ctx: RequestContext,
        order_id: str,
        target_status: OrderStatus,
        note: str = "",
    ) -> Order:
        """Transition an order to `target_status` and append an audit note."""
        order = self._load_order(ctx, order_id)
        if not order.can_transition_to(target_status):
            raise ValueError(
                f"Invalid order transition for '{order_id}': "
                f"{order.status.value} -> {target_status.value}."
            )

        order.status = target_status
        audit_entry = f"[{ctx.user_id}] transitioned to {target_status.value}"
        if note:
            audit_entry = f"{audit_entry}: {note}"
        order.notes.append(audit_entry)
        self._repo.save(order)
        return order

    def compute_invoice_preview(
        self,
        ctx: RequestContext,
        order_id: str,
        discount_bps: int = 0,
    ) -> dict[str, Any]:
        """Calculate subtotal, discount, tax, and net payable amount for an order."""
        order = self._load_order(ctx, order_id)
        subtotal = order.subtotal_cents()
        discount_cents = (subtotal * discount_bps) // 10_000
        discounted_subtotal = subtotal - discount_cents
        tax_cents = order.tax_cents(discounted_subtotal)
        payable_cents = discounted_subtotal + tax_cents

        return {
            "order_id": order.order_id,
            "tenant_id": order.tenant_id,
            "currency": "USD",
            "subtotal_cents": subtotal,
            "discount_bps": discount_bps,
            "discount_cents": discount_cents,
            "tax_cents": tax_cents,
            "payable_cents": payable_cents,
        }
