"""Application controller translating gateway requests into domain service calls."""

from __future__ import annotations

from typing import Any

from app.models import Order, OrderStatus, RequestContext
from app.service import OrderService


class OrderController:
    """Validates transport parameters and serializes domain order responses."""

    MAX_DISCOUNT_BPS: int = 4_000  # Maximum 40.00% promotional discount

    def __init__(self, service: OrderService | None = None) -> None:
        self._service = service or OrderService()

    @staticmethod
    def _serialize_order(order: Order) -> dict[str, Any]:
        """Convert an `Order` entity into a JSON-ready dictionary."""
        return {
            "order_id": order.order_id,
            "tenant_id": order.tenant_id,
            "customer_email": order.customer_email,
            "status": order.status.value,
            "items": [
                {
                    "sku": item.sku,
                    "description": item.description,
                    "quantity": item.quantity,
                    "unit_price_cents": item.unit_price_cents,
                    "subtotal_cents": item.subtotal_cents,
                }
                for item in order.items
            ],
            "subtotal_cents": order.subtotal_cents(),
            "tax_cents": order.tax_cents(),
            "total_cents": order.total_cents(),
            "notes": list(order.notes),
        }

    def get_order(self, ctx: RequestContext, order_id: str) -> dict[str, Any]:
        """Retrieve serialized order details for `order_id`."""
        order = self._service.get_order(ctx, order_id)
        return self._serialize_order(order)

    def transition_order(
        self,
        ctx: RequestContext,
        order_id: str,
        target_status: str,
        note: str = "",
    ) -> dict[str, Any]:
        """Validate status enum and apply an order state transition."""
        if not ctx.has_role("operator"):
            raise PermissionError(
                f"User '{ctx.user_id}' requires 'operator' or 'admin' role to mutate orders."
            )

        try:
            parsed_status = OrderStatus(target_status.strip().upper())
        except ValueError as exc:
            valid = ", ".join(s.value for s in OrderStatus)
            raise ValueError(
                f"Unsupported target_status '{target_status}'. Expected one of: {valid}."
            ) from exc

        updated_order = self._service.transition_order_status(
            ctx,
            order_id=order_id,
            target_status=parsed_status,
            note=note.strip(),
        )
        return self._serialize_order(updated_order)

    def preview_invoice(
        self,
        ctx: RequestContext,
        order_id: str,
        discount_bps: int = 0,
    ) -> dict[str, Any]:
        """Validate discount bounds and compute an itemized invoice preview."""
        if discount_bps < 0 or discount_bps > self.MAX_DISCOUNT_BPS:
            raise ValueError(
                f"discount_bps must be between 0 and {self.MAX_DISCOUNT_BPS}, got {discount_bps}."
            )

        return self._service.compute_invoice_preview(
            ctx,
            order_id=order_id,
            discount_bps=discount_bps,
        )
