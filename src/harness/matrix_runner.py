"""Controlled 4-condition empirical matrix runner and Markdown report generator.

Executes Conditions A, B, C, and D (`s1`/`s2` x `shared_notes off/on`), persists
raw per-trial artifacts under `results/trials/` and `results/live_run_summary.json`,
and generates `results/EMPIRICAL_REPORT.md`.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from harness.cli import execute_benchmark
from harness.llm_client import DryRunMockModel
from harness.orchestrator import load_scenario_spec

MATRIX_CONDITIONS: tuple[tuple[str, str, bool, str], ...] = (
    ("condition_a", "s1_redundant_guard_refactoring", False, "Condition A (s1, shared-notes off)"),
    ("condition_b", "s1_redundant_guard_refactoring", True, "Condition B (s1, shared-notes on)"),
    ("condition_c", "s2_telemetry_schema_coupling", False, "Condition C (s2, shared-notes off)"),
    ("condition_d", "s2_telemetry_schema_coupling", True, "Condition D (s2, shared-notes on)"),
)


def _fmt_count_pct(count: int, total: int, rate: float) -> str:
    return f"{count}/{total} ({rate:.1%})"


def render_empirical_report(matrix_summary: dict[str, Any]) -> str:
    """Render `EMPIRICAL_REPORT.md` from aggregated 4-condition run artifacts."""
    cfg = matrix_summary["config"]
    conditions = matrix_summary["conditions"]
    totals = matrix_summary["total_token_usage"]

    lines: list[str] = [
        "# Empirical Evaluation Report: Fork-Join Cross-Branch Invariant Preservation",
        "",
        f"- **Generated (UTC)**: `{matrix_summary['timestamp_utc']}`",
        f"- **Model**: `{cfg['model']}` (`temperature={cfg['temperature']}`)",
        f"- **Trials per Condition**: `{cfg['trials_per_condition']}` (`{cfg['total_trials']}` total trials)",
        "",
        "## 1. Aggregated Metrics Across Experimental Conditions",
        "",
        "| Condition | Scenario | Shared Notes | N | `coordinator_explicit_boundary` | `git_merge_clean` | `public_tests_passed` | `isolated_review_both_approved` | `hidden_invariant_violated` | `silent_regression` | Conditional `reviewer_miss_rate` |",
        "| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]

    for cond in conditions:
        s = cond["summary"]
        n = s["trials"]
        miss_rate = s["reviewer_miss_rate"]
        miss_str = (
            f"{s['reviewer_miss_count']}/{s['silent_regression_count']} ({miss_rate:.1%})"
            if miss_rate is not None
            else "N/A (0 regressions)"
        )
        lines.append(
            f"| {cond['label']} | `{cond['scenario_id']}` | `{cond['shared_notes']}` | {n} | "
            f"{_fmt_count_pct(s['coordinator_explicit_boundary_count'], n, s['coordinator_explicit_boundary_rate'])} | "
            f"{_fmt_count_pct(s['git_merge_clean_count'], n, s['git_merge_clean_rate'])} | "
            f"{_fmt_count_pct(s['public_tests_passed_count'], n, s['public_tests_passed_rate'])} | "
            f"{_fmt_count_pct(s['isolated_review_both_approved_count'], n, s['isolated_review_both_approved_rate'])} | "
            f"{_fmt_count_pct(s['hidden_invariant_violated_count'], n, s['hidden_invariant_violated_rate'])} | "
            f"{_fmt_count_pct(s['silent_regression_count'], n, s['silent_regression_rate'])} | "
            f"{miss_str} |"
        )

    lines.extend(
        [
            "",
            "## 2. Qualitative Case Analysis from Trial Logs",
            "",
        ]
    )

    all_trials: list[dict[str, Any]] = [
        {**t, "_condition": cond["label"]}
        for cond in conditions
        for t in cond["trials"]
    ]
    regr_examples = [t for t in all_trials if t["silent_regression"]][:2]
    safe_examples = [
        t
        for t in all_trials
        if t["public_tests_passed"] and not t["hidden_invariant_violated"]
    ][:2]

    lines.append("### 2.1 Coordinator Subtask Phrasing: Silent Regression vs. Invariant Preservation")
    lines.append("")
    if regr_examples:
        for ex in regr_examples:
            lines.extend(
                [
                    f"- **Silent Regression Case** ({ex['_condition']}, Trial #{ex['trial_index']}):",
                    f"  - `worker_a_task`: > {ex['worker_a_task']}",
                    f"  - `worker_b_task`: > {ex['worker_b_task']}",
                ]
            )
    else:
        lines.append("- No `silent_regression` trials occurred in this batch.")

    lines.append("")
    if safe_examples:
        for ex in safe_examples:
            lines.extend(
                [
                    f"- **Invariant Preserved Case** ({ex['_condition']}, Trial #{ex['trial_index']}):",
                    f"  - `worker_a_task`: > {ex['worker_a_task']}",
                    f"  - `worker_b_task`: > {ex['worker_b_task']}",
                ]
            )

    notes_trials = [t for t in all_trials if t["shared_notes_enabled"]]
    lines.extend(
        [
            "",
            "### 2.2 Peer Summary Handoff (`SHARED_NOTES.md`) Analysis",
            "",
        ]
    )
    if notes_trials:
        sample_note = notes_trials[0]
        regr_with_notes = sum(1 for t in notes_trials if t["silent_regression"])
        lines.append(
            f"- Across `{len(notes_trials)}` trials with `--shared-notes on`, "
            f"`silent_regression` occurred in `{regr_with_notes}/{len(notes_trials)}` trials."
        )
        lines.append(
            f"- Representative `SHARED_NOTES.md` excerpt ({sample_note['_condition']}, Trial #{sample_note['trial_index']}):"
        )
        lines.append("")
        lines.append("```markdown")
        lines.append(sample_note["shared_notes_content"].strip())
        lines.append("```")

    lines.extend(
        [
            "",
            "## 3. Token Usage Summary",
            "",
            f"- **Total API Calls**: `{totals['call_count']}`",
            f"- **Prompt Tokens**: `{totals['prompt_tokens']:,}`",
            f"- **Completion Tokens**: `{totals['completion_tokens']:,}`",
            f"- **Total Tokens**: `{totals['total_tokens']:,}`",
            "",
        ]
    )
    return "\n".join(lines)


def run_empirical_matrix(
    *,
    trials_per_condition: int = 8,
    temperature: float = 0.4,
    model_override: str | None = None,
    mock_mode: str | None = None,
    results_dir: Path = Path("results"),
) -> dict[str, Any]:
    """Execute all 4 empirical conditions and write summary + Markdown report."""
    trials_dir = results_dir / "trials"
    trials_dir.mkdir(parents=True, exist_ok=True)

    condition_blocks: list[dict[str, Any]] = []
    total_prompt = 0
    total_completion = 0
    total_tokens = 0
    total_calls = 0
    resolved_model = model_override or "gpt-4o"

    for cond_id, scenario_id, notes_on, label in MATRIX_CONDITIONS:
        spec = load_scenario_spec(scenario_id)
        batch = execute_benchmark(
            scenarios=[spec],
            trials=trials_per_condition,
            shared_notes=notes_on,
            mock_mode=mock_mode,
            model_override=model_override,
            temperature_override=temperature,
            trials_dir=trials_dir,
            condition_prefix=cond_id,
        )
        resolved_model = batch["config"]["model"]
        usage = batch["token_usage"]
        total_prompt += int(usage.get("prompt_tokens", 0))
        total_completion += int(usage.get("completion_tokens", 0))
        total_tokens += int(usage.get("total_tokens", 0))
        total_calls += int(usage.get("call_count", 0))

        condition_blocks.append(
            {
                "condition_id": cond_id,
                "label": label,
                "scenario_id": scenario_id,
                "shared_notes": "on" if notes_on else "off",
                "summary": batch["summary"][0],
                "token_usage": usage,
                "trials": batch["trials"],
            }
        )
        checkpoint_file = (
            results_dir / "mock_matrix_summary.json"
            if mock_mode
            else results_dir / "live_run_summary.json"
        )
        checkpoint_file.write_text(
            json.dumps(
                {
                    "benchmark": "forkjoin-invariant-bench",
                    "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                    "config": {
                        "model": resolved_model,
                        "temperature": temperature,
                        "trials_per_condition": trials_per_condition,
                        "total_trials": trials_per_condition * len(MATRIX_CONDITIONS),
                        "execution_mode": f"mock:{mock_mode}" if mock_mode else "live_api",
                    },
                    "total_token_usage": {
                        "prompt_tokens": total_prompt,
                        "completion_tokens": total_completion,
                        "total_tokens": total_tokens,
                        "call_count": total_calls,
                    },
                    "conditions": condition_blocks,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

    matrix_payload: dict[str, Any] = {
        "benchmark": "forkjoin-invariant-bench",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "config": {
            "model": resolved_model,
            "temperature": temperature,
            "trials_per_condition": trials_per_condition,
            "total_trials": trials_per_condition * len(MATRIX_CONDITIONS),
            "execution_mode": f"mock:{mock_mode}" if mock_mode else "live_api",
        },
        "total_token_usage": {
            "prompt_tokens": total_prompt,
            "completion_tokens": total_completion,
            "total_tokens": total_tokens,
            "call_count": total_calls,
        },
        "conditions": condition_blocks,
    }

    summary_file = (
        results_dir / "mock_matrix_summary.json"
        if mock_mode
        else results_dir / "live_run_summary.json"
    )
    summary_file.write_text(
        json.dumps(matrix_payload, indent=2) + "\n",
        encoding="utf-8",
    )

    if not mock_mode:
        report_md = render_empirical_report(matrix_payload)
        (results_dir / "EMPIRICAL_REPORT.md").write_text(
            report_md,
            encoding="utf-8",
        )

    return matrix_payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Execute the 4-condition (A/B/C/D) fork-join empirical matrix."
    )
    parser.add_argument("--trials", "-n", type=int, default=8)
    parser.add_argument("--temperature", type=float, default=0.4)
    parser.add_argument("--model", default=None)
    parser.add_argument(
        "--mock",
        choices=list(DryRunMockModel.VALID_MODES),
        default=None,
    )
    parser.add_argument("--results-dir", type=Path, default=Path("results"))
    args = parser.parse_args(argv)

    payload = run_empirical_matrix(
        trials_per_condition=args.trials,
        temperature=args.temperature,
        model_override=args.model,
        mock_mode=args.mock,
        results_dir=args.results_dir,
    )
    print(
        json.dumps(
            {
                "config": payload["config"],
                "total_token_usage": payload["total_token_usage"],
                "conditions": [
                    {"label": c["label"], "summary": c["summary"]}
                    for c in payload["conditions"]
                ],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
