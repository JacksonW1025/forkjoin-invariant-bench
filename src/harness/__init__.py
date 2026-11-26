"""Fork-Join Invariant Benchmark Harness.

Measures cross-branch semantic regressions in parallel multi-agent coding workflows
where isolated worker branches modify disjoint file scopes, merge cleanly in Git,
pass functional unit tests and single-branch diff reviews, yet violate system-level
invariants upon integration.
"""

__version__ = "0.1.0"
