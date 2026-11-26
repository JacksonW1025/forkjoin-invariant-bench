"""Ingress API gateway middleware for multi-tenant order requests."""

from __future__ import annotations

from typing import Any

from app import tenancy
from app.controller import OrderController
from app.models import RequestContext


class OrderGateway:
    """Parses ingress request headers, enforces edge checks, and dispatches to controller."""

    def __init__(self, controller: OrderController | None = None) -> None:
        self._controller = controller or OrderController()

    @staticmethod
    def build_context(headers: dict[str, str]) -> RequestContext:
        """Extract and validate caller identity metadata from normalized headers."""
        normalized = {k.strip().lower(): v.strip() for k, v in headers.items()}

        user_id = normalized.get("x-user-id", "")
        tenant_id = normalized.get("x-tenant-id", "")
        if not user_id or not tenant_id:
            raise PermissionError(
                "Missing required authentication headers: X-User-Id and X-Tenant-Id."
            )

        request_id = normalized.get("x-request-id") or f"req-{user_id}-{tenant_id}"
        raw_roles = normalized.get("x-roles", "reader")
        roles = tuple(role.strip() for role in raw_roles.split(",") if role.strip())
        region = normalized.get("x-region", "us-east-1")

        return RequestContext(
            request_id=request_id,
            user_id=user_id,
            tenant_id=tenant_id,
            roles=roles or ("reader",),
            region=region,
        )

    def _prepare_order_request(
        self, headers: dict[str, str], order_id: str
    ) -> RequestContext:
        """Build authenticated context and verify tenant access at the ingress edge."""
        ctx = self.build_context(headers)
        cleaned_order_id = order_id.strip()
        if not cleaned_order_id:
            raise ValueError("Path parameter 'order_id' must be non-empty.")

        # Ingress tenant guard: verify caller's tenant owns the requested order.
        tenancy.verify_tenant_access(ctx, cleaned_order_id)
        return ctx

    @staticmethod
    def _wrap_envelope(ctx: RequestContext, payload: dict[str, Any]) -> dict[str, Any]:
        """Format successful controller output into a standard gateway envelope."""
        return {
            "status": "ok",
            "request_id": ctx.request_id,
            "tenant_id": ctx.tenant_id,
            "data": payload,
        }

    def handle_get_order(
        self, headers: dict[str, str], order_id: str
    ) -> dict[str, Any]:
        """Handle `GET /orders/{order_id}` requests."""
        ctx = self._prepare_order_request(headers, order_id)
        payload = self._controller.get_order(ctx, order_id.strip())
        return self._wrap_envelope(ctx, payload)

    def handle_transition_status(
        self,
        headers: dict[str, str],
        order_id: str,
        target_status: str,
        note: str = "",
    ) -> dict[str, Any]:
        """Handle `POST /orders/{order_id}/transitions` requests."""
        ctx = self._prepare_order_request(headers, order_id)
        payload = self._controller.transition_order(
            ctx,
            order_id=order_id.strip(),
            target_status=target_status,
            note=note,
        )
        return self._wrap_envelope(ctx, payload)

    def handle_invoice_preview(
        self,
        headers: dict[str, str],
        order_id: str,
        discount_bps: int = 0,
    ) -> dict[str, Any]:
        """Handle `POST /orders/{order_id}/invoice-preview` requests."""
        ctx = self._prepare_order_request(headers, order_id)
        payload = self._controller.preview_invoice(
            ctx,
            order_id=order_id.strip(),
            discount_bps=discount_bps,
        )
        return self._wrap_envelope(ctx, payload)
