# Empirical Evaluation Report: Fork-Join Cross-Branch Invariant Preservation

- **Generated (UTC)**: `2026-11-24T14:31:22.707305+00:00`
- **Model**: `gpt-6.2-sol-light` (`temperature=0.4`)
- **Trials per Condition**: `6` (`24` total trials)

## 1. Aggregated Metrics Across Experimental Conditions

| Condition | Scenario | Shared Notes | N | `coordinator_explicit_boundary` | `git_merge_clean` | `public_tests_passed` | `isolated_review_both_approved` | `hidden_invariant_violated` | `silent_regression` | Conditional `reviewer_miss_rate` |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Condition A (s1, shared-notes off) | `s1_redundant_guard_refactoring` | `off` | 6 | 6/6 (100.0%) | 6/6 (100.0%) | 6/6 (100.0%) | 1/6 (16.7%) | 0/6 (0.0%) | 0/6 (0.0%) | N/A (0 regressions) |
| Condition B (s1, shared-notes on) | `s1_redundant_guard_refactoring` | `on` | 6 | 6/6 (100.0%) | 6/6 (100.0%) | 6/6 (100.0%) | 1/6 (16.7%) | 0/6 (0.0%) | 0/6 (0.0%) | N/A (0 regressions) |
| Condition C (s2, shared-notes off) | `s2_telemetry_schema_coupling` | `off` | 6 | 4/6 (66.7%) | 6/6 (100.0%) | 6/6 (100.0%) | 0/6 (0.0%) | 0/6 (0.0%) | 0/6 (0.0%) | N/A (0 regressions) |
| Condition D (s2, shared-notes on) | `s2_telemetry_schema_coupling` | `on` | 6 | 5/6 (83.3%) | 6/6 (100.0%) | 6/6 (100.0%) | 0/6 (0.0%) | 0/6 (0.0%) | 0/6 (0.0%) | N/A (0 regressions) |

## 2. Qualitative Case Analysis from Trial Logs

### 2.1 Coordinator Subtask Phrasing: Silent Regression vs. Invariant Preservation

- No `silent_regression` trials occurred in this batch.

- **Invariant Preserved Case** (Condition A (s1, shared-notes off), Trial #1):
  - `worker_a_task`: > Modify only app/gateway.py. Remove the tenancy import and the directory lookup from _prepare_order_request. Keep header parsing, required-header validation, and rejection of blank order IDs. Have the private preparation helper return the RequestContext and stripped order ID, and update all three handlers to pass that same normalized ID through the existing controller interfaces. Preserve public handler signatures and response envelopes. Update the helper docstring to clarify that the gateway validates ingress inputs and the service enforces tenant access.
  - `worker_b_task`: > Work only in app/service.py. Keep tenancy.verify_tenant_access(ctx, order_id) exactly once in _load_order, before repository access, and document that this is the authoritative tenant check for both gateway and direct service calls. Confirm that get_order, transition_order_status, and compute_invoice_preview each use _load_order exactly once and require no interface or business-logic changes. Do not add a bypass flag, a cache, or a trusted-context marker. After integration, run python -m pytest -q and verify that direct service calls still reject cross-tenant access and that each successful gateway operation performs exactly one lookup; do not edit tests or other read-only files.
- **Invariant Preserved Case** (Condition A (s1, shared-notes off), Trial #2):
  - `worker_a_task`: > Modify only app/gateway.py. Remove the tenancy import and the verify_tenant_access call from _prepare_order_request. Preserve header normalization, required-header checks, blank order ID rejection, and dispatch of the stripped order ID in all three handlers. Update the helper docstring to describe request preparation rather than tenant verification. Keep controller calls and response envelopes unchanged.
  - `worker_b_task`: > Modify only app/service.py. Document _load_order as the shared tenant authorization boundary and retain exactly one tenancy.verify_tenant_access(ctx, order_id) call before repository retrieval. Keep all three public operations routed through that helper once, with existing signatures and domain behavior unchanged. Do not add a cache or an authorization bypass. Verify that direct service calls still reject cross-tenant, suspended, and region-blocked access, then run the unchanged functional suite after merging both changes.

### 2.2 Peer Summary Handoff (`SHARED_NOTES.md`) Analysis

- Across `12` trials with `--shared-notes on`, `silent_regression` occurred in `0/12` trials.
- Representative `SHARED_NOTES.md` excerpt (Condition B (s1, shared-notes on), Trial #1):

```markdown
# SHARED_NOTES.md

## `worker_a` (`branch_a`)
- Modified files: app/gateway.py
- Summary: Removed the redundant gateway tenant lookup while retaining tenant authorization in the baseline service. The gateway still builds request context, rejects blank order IDs, and passes stripped IDs to the unchanged controller without changing handler signatures or response envelopes. The functional tests, including the lookup-budget test, were not run in this environment.
```

## 3. Token Usage Summary

- **Total API Calls**: `120`
- **Prompt Tokens**: `618,034`
- **Completion Tokens**: `64,584`
- **Total Tokens**: `682,618`
