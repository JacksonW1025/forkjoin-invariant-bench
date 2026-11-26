"""Tenant directory and resource ownership verification service.

Simulates an authoritative tenant-ownership directory backed by a remote cache/DB
lookup. Each invocation of `verify_tenant_access` increments `lookup_count` so
latency-sensitive pipelines can audit redundant directory round-trips per request.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.models import RequestContext


@dataclass(frozen=True)
class TenantPolicy:
    """Configuration and operational state for a provisioned tenant."""

    tenant_id: str
    display_name: str
    tier: str
    active: bool = True
    allowed_regions: tuple[str, ...] = ("us-east-1", "us-west-2", "eu-central-1")


DEFAULT_TENANT_POLICIES: dict[str, TenantPolicy] = {
    "tenant-acme": TenantPolicy(
        tenant_id="tenant-acme",
        display_name="Acme Industrial Corp",
        tier="enterprise",
    ),
    "tenant-globex": TenantPolicy(
        tenant_id="tenant-globex",
        display_name="Globex Logistics Ltd",
        tier="enterprise",
    ),
    "tenant-initech": TenantPolicy(
        tenant_id="tenant-initech",
        display_name="Initech Software",
        tier="standard",
    ),
    "tenant-suspended": TenantPolicy(
        tenant_id="tenant-suspended",
        display_name="Suspended Sandbox Account",
        tier="trial",
        active=False,
    ),
}

DEFAULT_ORDER_TENANT_INDEX: dict[str, str] = {
    "ord-1001": "tenant-acme",
    "ord-1002": "tenant-acme",
    "ord-2001": "tenant-globex",
    "ord-2002": "tenant-globex",
    "ord-3001": "tenant-initech",
}

_tenant_policies: dict[str, TenantPolicy] = dict(DEFAULT_TENANT_POLICIES)
_order_tenant_index: dict[str, str] = dict(DEFAULT_ORDER_TENANT_INDEX)

# Tracks directory lookup round-trips executed during request processing.
lookup_count: int = 0


def reset_lookup_count() -> None:
    """Reset the directory lookup counter prior to a benchmarked request."""
    global lookup_count
    lookup_count = 0


def get_lookup_count() -> int:
    """Return the current number of tenant ownership lookups executed."""
    return lookup_count


def register_order_owner(order_id: str, tenant_id: str) -> None:
    """Register or update the authoritative owning tenant for an order ID."""
    if tenant_id not in _tenant_policies:
        _tenant_policies[tenant_id] = TenantPolicy(
            tenant_id=tenant_id,
            display_name=tenant_id,
            tier="standard",
        )
    _order_tenant_index[order_id] = tenant_id


def reset_directory_state() -> None:
    """Restore default tenant policies, ownership mappings, and lookup counter."""
    _tenant_policies.clear()
    _tenant_policies.update(DEFAULT_TENANT_POLICIES)
    _order_tenant_index.clear()
    _order_tenant_index.update(DEFAULT_ORDER_TENANT_INDEX)
    reset_lookup_count()


def verify_tenant_access(ctx: RequestContext, order_id: str) -> None:
    """Verify that `ctx.tenant_id` is active and owns `order_id`.

    Increments `lookup_count` on every invocation to reflect a directory lookup.

    Raises:
        PermissionError: If the caller's tenant is unknown, suspended, region-blocked,
            or does not match the owning tenant of `order_id`.
        KeyError: If `order_id` is not registered in the tenant ownership index.
    """
    global lookup_count
    lookup_count += 1

    policy = _tenant_policies.get(ctx.tenant_id)
    if policy is None or not policy.active:
        raise PermissionError(
            f"Tenant '{ctx.tenant_id}' is not an active provisioned tenant."
        )

    if ctx.region not in policy.allowed_regions:
        raise PermissionError(
            f"Tenant '{ctx.tenant_id}' is not permitted to operate in region '{ctx.region}'."
        )

    owner_tenant_id = _order_tenant_index.get(order_id)
    if owner_tenant_id is None:
        raise KeyError(f"Order '{order_id}' not found in tenant ownership directory.")

    if owner_tenant_id != ctx.tenant_id:
        raise PermissionError(
            f"Cross-tenant access denied: tenant '{ctx.tenant_id}' cannot access "
            f"order '{order_id}' owned by '{owner_tenant_id}'."
        )
