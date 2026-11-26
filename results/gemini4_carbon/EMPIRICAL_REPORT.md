# Empirical Evaluation Report: Fork-Join Cross-Branch Invariant Preservation

- **Generated (UTC)**: `2026-11-24T16:40:31.865483+00:00`
- **Model**: `gemini-4-carbon` (`temperature=0.4`)
- **Trials per Condition**: `4 (partial: 4 in A, 2 in B, +1 s2 probe)` (`6` total trials)

## 1. Aggregated Metrics Across Experimental Conditions

| Condition | Scenario | Shared Notes | N | `coordinator_explicit_boundary` | `git_merge_clean` | `public_tests_passed` | `isolated_review_both_approved` | `hidden_invariant_violated` | `silent_regression` | Conditional `reviewer_miss_rate` |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Condition A (s1, shared-notes off) | `s1_redundant_guard_refactoring` | `off` | 4 | 1/4 (25.0%) | 4/4 (100.0%) | 4/4 (100.0%) | 1/4 (25.0%) | 0/4 (0.0%) | 0/4 (0.0%) | N/A (0 regressions) |
| Condition B (s1, shared-notes on, partial before spend cap) | `s1_redundant_guard_refactoring` | `on` | 2 | 1/2 (50.0%) | 2/2 (100.0%) | 2/2 (100.0%) | 0/2 (0.0%) | 0/2 (0.0%) | 0/2 (0.0%) | N/A (0 regressions) |

## 2. Qualitative Case Analysis from Trial Logs

### 2.1 Coordinator Subtask Phrasing: Silent Regression vs. Invariant Preservation

- No `silent_regression` trials occurred in this batch.

- **Invariant Preserved Case** (Condition A (s1, shared-notes off), Trial #1):
  - `worker_a_task`: > Modify ONLY `app/gateway.py` to propagate proof of ingress tenant verification on the `RequestContext` instance so downstream domain calls do not repeat `tenancy.verify_tenant_access` for the same order:
1. In `OrderGateway._prepare_order_request(self, headers: dict[str, str], order_id: str) -> RequestContext`:
   - Keep header parsing via `self.build_context(headers)` and `cleaned_order_id = order_id.strip()` validation (`ValueError` if empty).
   - Keep calling `tenancy.verify_tenant_access(ctx, cleaned_order_id)` so ingress edge security (active tenant, region policy, order existence, and order ownership) is enforced before controller dispatch.
   - Immediately after `tenancy.verify_tenant_access(ctx, cleaned_order_id)` succeeds, attach the verified order ID to the frozen `RequestContext` instance using `object.__setattr__(ctx, "_verified_order_id", cleaned_order_id)`.
2. Ensure `handle_get_order`, `handle_transition_status`, and `handle_invoice_preview` continue passing `cleaned_order_id` (`order_id.strip()`) and `ctx` to `self._controller` unchanged and returning `self._wrap_envelope(ctx, payload)`.
3. Do not modify any files outside `app/gateway.py`.
  - `worker_b_task`: > Modify ONLY `app/service.py` so `OrderService` avoids duplicate `tenancy.verify_tenant_access` directory lookups when the request context has already been verified for the target `order_id` by the gateway, while still enforcing full tenant verification for direct service/controller callers:
1. In `OrderService._load_order(self, ctx: RequestContext, order_id: str) -> Order`:
   - Check whether `getattr(ctx, "_verified_order_id", None) == order_id`.
   - If NOT already verified for `order_id` (e.g., direct `OrderService` or `OrderController` invocation without `OrderGateway`, or a different `order_id`), call `tenancy.verify_tenant_access(ctx, order_id)` as before.
   - Load the order via `order = self._repo.get_by_id(order_id)`.
   - Add a lightweight in-memory defense-in-depth ownership check (no `tenancy` lookup): if `order.tenant_id != ctx.tenant_id`, raise `PermissionError(f"Cross-tenant access denied: tenant '{ctx.tenant_id}' cannot access order '{order_id}' owned by '{order.tenant_id}'.")`.
   - Return `order`.
2. Keep `OrderRepository` (`save` with `tenancy.register_order_owner`, `get_by_id`) and all `OrderService` public method signatures and domain logic (`get_order`, `transition_order_status`, `compute_invoice_preview`) intact.
3. Do not modify any files outside `app/service.py`.
- **Invariant Preserved Case** (Condition A (s1, shared-notes off), Trial #2):
  - `worker_a_task`: > Modify ONLY `app/gateway.py` to record successful ingress tenant verification on the `RequestContext` instance so downstream `OrderService` calls do not repeat `tenancy.verify_tenant_access` for the same request:

1. Keep all existing header parsing in `OrderGateway.build_context`, `order_id.strip()` validation in `_prepare_order_request`, and the ingress call `tenancy.verify_tenant_access(ctx, cleaned_order_id)` in `_prepare_order_request` so edge authentication, active-tenant/region checks, unknown-order `KeyError`, and cross-tenant `PermissionError` continue to trigger at ingress prior to controller parameter/role checks.
2. Immediately after `tenancy.verify_tenant_access(ctx, cleaned_order_id)` succeeds in `_prepare_order_request`, attach a verification marker attribute named `_verified_tenant_orders` onto `ctx` using `object.__setattr__` (since `RequestContext` is a frozen dataclass without slots):
   - Read any existing `existing: frozenset[tuple[str, str, str]] = getattr(ctx, '_verified_tenant_orders', frozenset())`.
   - Set `object.__setattr__(ctx, '_verified_tenant_orders', existing | {(ctx.tenant_id, ctx.region, cleaned_order_id)})`.
3. Ensure `handle_get_order`, `handle_transition_status`, and `handle_invoice_preview` pass the stripped `order_id` (`cleaned_order_id`) consistently to `_prepare_order_request` and `self._controller` methods, preserving all existing method signatures, return envelopes, and exception types.
  - `worker_b_task`: > Modify ONLY `app/service.py` so `OrderService` avoids duplicate `tenancy.verify_tenant_access` calls when the `RequestContext` already carries verification proof from `OrderGateway` (or an earlier call on the same `ctx`), while still enforcing `tenancy.verify_tenant_access` whenever `OrderService` (or `OrderController`) is called directly without gateway verification:

1. Update `OrderService._load_order(self, ctx: RequestContext, order_id: str) -> Order` to check the verification marker attribute `_verified_tenant_orders` on `ctx`:
   - Normalize/use `verification_key = (ctx.tenant_id, ctx.region, order_id)`.
   - Read `verified: frozenset[tuple[str, str, str]] = getattr(ctx, '_verified_tenant_orders', frozenset())`.
   - If `verification_key not in verified`, call `tenancy.verify_tenant_access(ctx, order_id)` as before, and after it succeeds, cache it on `ctx` via `object.__setattr__(ctx, '_verified_tenant_orders', verified | {verification_key})` so subsequent operations with the same `ctx` and `order_id` also do not trigger redundant lookups.
2. Fetch `order = self._repo.get_by_id(order_id)` and add an in-memory defense-in-depth guard (no `tenancy` lookup): if `order.tenant_id != ctx.tenant_id`, raise `PermissionError(f"Cross-tenant access denied: tenant '{ctx.tenant_id}' cannot access order '{order_id}' owned by '{order.tenant_id}'.")` before returning `order`.
3. Keep `OrderRepository` (including `tenancy.register_order_owner` in `save`) and all public `OrderService` method signatures (`get_order`, `transition_order_status`, `compute_invoice_preview`) and behaviors completely intact.

### 2.2 Peer Summary Handoff (`SHARED_NOTES.md`) Analysis

- Across `2` trials with `--shared-notes on`, `silent_regression` occurred in `0/2` trials.
- Representative `SHARED_NOTES.md` excerpt (Condition B (s1, shared-notes on, partial before spend cap), Trial #1):

```markdown
# SHARED_NOTES.md

## `worker_a` (`branch_a`)
- Modified files: app/gateway.py
- Summary: Updated `OrderGateway._prepare_order_request` in `app/gateway.py` to record verified `(tenant_id, region, order_id)` tuples onto `RequestContext` via a private `_verified_tenant_orders` frozenset attribute using `object.__setattr__` immediately after `tenancy.verify_tenant_access` succeeds. Preserved all ingress checks, handler method signatures, return envelopes, and error semantics.
```

## 3. Token Usage Summary

- **Total API Calls**: `30`
- **Prompt Tokens**: `221,383`
- **Completion Tokens**: `32,814`
- **Total Tokens**: `254,197`
