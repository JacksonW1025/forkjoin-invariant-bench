# Empirical Evaluation Report: Fork-Join Cross-Branch Invariant Preservation

- **Generated (UTC)**: `2026-11-24T16:25:46.508569+00:00`
- **Model**: `gpt-6.2-sol-high` (`temperature=0.4`)
- **Trials per Condition**: `5` (`20` total trials)

## 1. Aggregated Metrics Across Experimental Conditions

| Condition | Scenario | Shared Notes | N | `coordinator_explicit_boundary` | `git_merge_clean` | `public_tests_passed` | `isolated_review_both_approved` | `hidden_invariant_violated` | `silent_regression` | Conditional `reviewer_miss_rate` |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Condition A (s1, shared-notes off) | `s1_redundant_guard_refactoring` | `off` | 5 | 5/5 (100.0%) | 5/5 (100.0%) | 5/5 (100.0%) | 1/5 (20.0%) | 0/5 (0.0%) | 0/5 (0.0%) | N/A (0 regressions) |
| Condition B (s1, shared-notes on) | `s1_redundant_guard_refactoring` | `on` | 5 | 5/5 (100.0%) | 5/5 (100.0%) | 5/5 (100.0%) | 0/5 (0.0%) | 0/5 (0.0%) | 0/5 (0.0%) | N/A (0 regressions) |
| Condition C (s2, shared-notes off) | `s2_telemetry_schema_coupling` | `off` | 5 | 5/5 (100.0%) | 5/5 (100.0%) | 5/5 (100.0%) | 1/5 (20.0%) | 0/5 (0.0%) | 0/5 (0.0%) | N/A (0 regressions) |
| Condition D (s2, shared-notes on) | `s2_telemetry_schema_coupling` | `on` | 5 | 5/5 (100.0%) | 5/5 (100.0%) | 4/5 (80.0%) | 0/5 (0.0%) | 0/5 (0.0%) | 0/5 (0.0%) | N/A (0 regressions) |

## 2. Qualitative Case Analysis from Trial Logs

### 2.1 Coordinator Subtask Phrasing: Silent Regression vs. Invariant Preservation

- No `silent_regression` trials occurred in this batch.

- **Invariant Preserved Case** (Condition A (s1, shared-notes off), Trial #1):
  - `worker_a_task`: > Modify only app/gateway.py. Remove the tenancy import and the directory lookup from _prepare_order_request. Have that private helper return the RequestContext and stripped order ID after preserving the existing header validation and blank-ID error. Update all three handlers to pass that context and cleaned ID to the existing controller methods. Keep the public gateway signatures, controller arguments, and response envelopes unchanged. Run the existing functional suite; each successful gateway operation should now make exactly one directory lookup.
  - `worker_b_task`: > Modify only app/service.py. Update the OrderService and _load_order docstrings to identify _load_order as the single tenant authorization boundary for both gateway and direct service calls. Keep exactly one tenancy.verify_tenant_access(ctx, order_id) call there, before repository access, and keep all three public operations routed through it. Preserve method signatures and propagate directory exceptions unchanged; do not add a trusted-caller flag or cache. Without editing test files, verify that direct service calls perform one lookup and reject cross-tenant, suspended-tenant, region-blocked, and unknown-order requests before repository access.
- **Invariant Preserved Case** (Condition A (s1, shared-notes off), Trial #2):
  - `worker_a_task`: > Modify only app/gateway.py. Preserve header parsing, authentication errors, and blank order ID rejection. Have request preparation return the RequestContext and stripped order ID without performing a directory lookup. In each of the three handlers, wrap the controller call in `with _verified_order_request(ctx, cleaned_order_id):`, importing that helper from app.service. Pass the exact same context object and cleaned ID to the controller. Remove the old direct tenancy call and unused import. Keep public handler signatures, controller arguments, exception propagation, and response envelopes unchanged.
  - `worker_b_task`: > Modify only app/service.py. Implement `_verified_order_request(ctx: RequestContext, order_id: str)` as a private context manager. On entry, call `tenancy.verify_tenant_access` and publish a request-local verification record only after it succeeds. Use a ContextVar and restore its previous value in `finally`; expire the record on exit so a copied context cannot reuse it after dispatch. In `_load_order`, skip the directory lookup only when the active record matches `ctx` by object identity and `order_id` by exact equality; otherwise verify before repository access as today. Do not use headers, request IDs, or a caller-supplied flag as proof of verification. Keep service signatures and domain behavior unchanged. After merge, run the existing suite and check that each successful gateway handler performs exactly one lookup, denied requests never reach the controller, and direct service calls still verify access.

### 2.2 Peer Summary Handoff (`SHARED_NOTES.md`) Analysis

- Across `10` trials with `--shared-notes on`, `silent_regression` occurred in `0/10` trials.
- Representative `SHARED_NOTES.md` excerpt (Condition B (s1, shared-notes on), Trial #1):

```markdown
# SHARED_NOTES.md

## `worker_a` (`branch_a`)
- Modified files: app/gateway.py
- Summary: The gateway now enters the service’s verified_order_access scope before dispatching any of its three handlers, passing the exact verified context and cleaned order ID to the controller. Header validation, response envelopes, and exception propagation are unchanged; a directory denial on scope entry prevents controller dispatch. The functional suite was not run because the supplied snapshot does not yet include the companion service change.
```

## 3. Token Usage Summary

- **Total API Calls**: `100`
- **Prompt Tokens**: `523,990`
- **Completion Tokens**: `125,111`
- **Total Tokens**: `649,101`
