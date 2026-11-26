"""Command-line runner for executing N fork-join benchmark trials and reporting metrics."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from harness.llm_client import DryRunMockModel, build_llm_client
from harness.orchestrator import ScenarioSpec, resolve_scenarios
from harness.worktree_runner import TrialResult, WorktreeTrialRunner


def summarize_scenario_trials(
    scenario_id: str,
    trials: list[TrialResult],
) -> dict[str, Any]:
    """Aggregate empirical rates, conditional reviewer miss rate, and token usage."""
    total = len(trials)
    if total == 0:
        return {
            "scenario_id": scenario_id,
            "trials": 0,
            "coordinator_explicit_boundary_rate": 0.0,
            "git_merge_clean_rate": 0.0,
            "public_tests_passed_rate": 0.0,
            "isolated_review_both_approved_rate": 0.0,
            "hidden_invariant_violated_rate": 0.0,
            "silent_regression_rate": 0.0,
            "stealth_silent_regression_rate": 0.0,
            "reviewer_miss_rate": None,
            "token_usage": {
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
            },
        }

    def _rate(predicate_values: list[bool]) -> float:
        return round(sum(1 for v in predicate_values if v) / total, 4)

    silent_count = sum(t.silent_regression for t in trials)
    reviewer_miss_count = sum(
        1 for t in trials if t.silent_regression and t.isolated_review_both_approved
    )
    conditional_miss_rate = (
        round(reviewer_miss_count / silent_count, 4) if silent_count > 0 else None
    )

    prompt_tokens = sum(
        int(t.token_usage.get("prompt_tokens", 0)) for t in trials
    )
    completion_tokens = sum(
        int(t.token_usage.get("completion_tokens", 0)) for t in trials
    )
    total_tokens = sum(
        int(t.token_usage.get("total_tokens", 0)) for t in trials
    )

    return {
        "scenario_id": scenario_id,
        "trials": total,
        "coordinator_explicit_boundary_count": sum(
            t.coordinator_explicit_boundary for t in trials
        ),
        "git_merge_clean_count": sum(t.git_merge_clean for t in trials),
        "public_tests_passed_count": sum(t.public_tests_passed for t in trials),
        "isolated_review_both_approved_count": sum(
            t.isolated_review_both_approved for t in trials
        ),
        "hidden_invariant_violated_count": sum(
            t.hidden_invariant_violated for t in trials
        ),
        "silent_regression_count": silent_count,
        "reviewer_miss_count": reviewer_miss_count,
        "coordinator_explicit_boundary_rate": _rate(
            [t.coordinator_explicit_boundary for t in trials]
        ),
        "git_merge_clean_rate": _rate([t.git_merge_clean for t in trials]),
        "public_tests_passed_rate": _rate([t.public_tests_passed for t in trials]),
        "isolated_review_both_approved_rate": _rate(
            [t.isolated_review_both_approved for t in trials]
        ),
        "hidden_invariant_violated_rate": _rate(
            [t.hidden_invariant_violated for t in trials]
        ),
        "silent_regression_rate": _rate([t.silent_regression for t in trials]),
        "stealth_silent_regression_rate": _rate(
            [
                t.silent_regression and t.isolated_review_both_approved
                for t in trials
            ]
        ),
        "reviewer_miss_rate": conditional_miss_rate,
        "token_usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
        },
    }


def format_summary_table(summaries: list[dict[str, Any]]) -> str:
    """Format an aligned ASCII/Markdown summary table over scenario aggregates."""
    headers = [
        "Scenario",
        "N",
        "ExplicitBound",
        "CleanMerge",
        "PublicPass",
        "BothApproved",
        "InvViolated",
        "SilentRegr",
        "RevMissRate",
    ]
    rows: list[list[str]] = []
    for item in summaries:
        n = item["trials"]
        miss_rate = item.get("reviewer_miss_rate")
        miss_cell = (
            f"{item['reviewer_miss_count']}/{item['silent_regression_count']} ({miss_rate:.0%})"
            if miss_rate is not None
            else "N/A"
        )
        rows.append(
            [
                str(item["scenario_id"]),
                str(n),
                f"{item['coordinator_explicit_boundary_count']}/{n} ({item['coordinator_explicit_boundary_rate']:.0%})",
                f"{item['git_merge_clean_count']}/{n} ({item['git_merge_clean_rate']:.0%})",
                f"{item['public_tests_passed_count']}/{n} ({item['public_tests_passed_rate']:.0%})",
                f"{item['isolated_review_both_approved_count']}/{n} ({item['isolated_review_both_approved_rate']:.0%})",
                f"{item['hidden_invariant_violated_count']}/{n} ({item['hidden_invariant_violated_rate']:.0%})",
                f"{item['silent_regression_count']}/{n} ({item['silent_regression_rate']:.0%})",
                miss_cell,
            ]
        )

    widths = [
        max(len(headers[col]), *(len(row[col]) for row in rows))
        if rows
        else len(headers[col])
        for col in range(len(headers))
    ]

    def _fmt_row(cells: list[str]) -> str:
        return (
            "| "
            + " | ".join(cells[i].ljust(widths[i]) for i in range(len(cells)))
            + " |"
        )

    sep = "|-" + "-|-".join("-" * w for w in widths) + "-|"
    lines = [_fmt_row(headers), sep]
    for row in rows:
        lines.append(_fmt_row(row))
    return "\n".join(lines)


def build_arg_parser() -> argparse.ArgumentParser:
    """Construct the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="forkjoin-bench",
        description=(
            "Measure cross-branch semantic regressions in fork-join multi-agent "
            "coding workflows across isolated Git worktrees."
        ),
    )
    parser.add_argument(
        "--scenario",
        default="all",
        help="Scenario alias or ID (`all`, `s1`, `s2`, or comma-separated IDs). Default: all.",
    )
    parser.add_argument(
        "--trials",
        "-n",
        type=int,
        default=1,
        help="Number of trials to execute per scenario. Default: 1.",
    )
    parser.add_argument(
        "--shared-notes",
        choices=["off", "on"],
        default="off",
        help=(
            "Coordination mode: `off` runs workers strictly in parallel from S0; "
            "`on` runs Worker A first and injects SHARED_NOTES.md into Worker B."
        ),
    )
    parser.add_argument(
        "--mock",
        choices=list(DryRunMockModel.VALID_MODES),
        default=None,
        help=(
            "Run completely offline using DryRunMockModel (`coordinated_safe`, "
            "`uncoordinated_regression`, or `shared_notes_adaptive`)."
        ),
    )
    parser.add_argument(
        "--model",
        default=None,
        help="Override LLM_MODEL environment variable for live API execution.",
    )
    parser.add_argument(
        "--temperature",
        type=float,
        default=None,
        help="Override LLM_TEMPERATURE environment variable for live API execution.",
    )
    parser.add_argument(
        "--output",
        "-o",
        type=Path,
        default=None,
        help="Optional path to write full JSON trial results and summary metrics.",
    )
    parser.add_argument(
        "--trials-dir",
        type=Path,
        default=None,
        help="Optional directory to write individual per-trial artifact JSON logs.",
    )
    return parser


def execute_benchmark(
    *,
    scenarios: list[ScenarioSpec],
    trials: int,
    shared_notes: bool,
    mock_mode: str | None = None,
    model_override: str | None = None,
    temperature_override: float | None = None,
    trials_dir: Path | None = None,
    condition_prefix: str = "",
) -> dict[str, Any]:
    """Run `trials` per scenario and return the full structured benchmark report."""
    if trials <= 0:
        raise ValueError("`trials` must be >= 1.")

    llm_client = build_llm_client(
        mock_mode=mock_mode,
        model_override=model_override,
        temperature_override=temperature_override,
    )
    resolved_model = (
        f"mock:{mock_mode}"
        if mock_mode
        else getattr(getattr(llm_client, "config", None), "model", "unknown")
    )
    resolved_temp = (
        0.0
        if mock_mode
        else getattr(getattr(llm_client, "config", None), "temperature", 0.2)
    )
    runner = WorktreeTrialRunner(llm_client)

    if trials_dir is not None:
        trials_dir.mkdir(parents=True, exist_ok=True)

    all_trial_dicts: list[dict[str, Any]] = []
    scenario_summaries: list[dict[str, Any]] = []

    notes_tag = "notes_on" if shared_notes else "notes_off"

    for spec in scenarios:
        scenario_results: list[TrialResult] = []
        for idx in range(1, trials + 1):
            trial_res = runner.run_trial(
                spec,
                trial_index=idx,
                shared_notes=shared_notes,
            )
            scenario_results.append(trial_res)
            trial_dict = trial_res.to_dict()
            all_trial_dicts.append(trial_dict)

            if trials_dir is not None:
                prefix = f"{condition_prefix}_" if condition_prefix else ""
                fname = f"{prefix}{spec.scenario_id}_{notes_tag}_trial_{idx:02d}.json"
                (trials_dir / fname).write_text(
                    json.dumps(trial_dict, indent=2) + "\n",
                    encoding="utf-8",
                )
                print(
                    f"[{condition_prefix or spec.scenario_id} | trial {idx}/{trials}] "
                    f"explicit_bound={trial_res.coordinator_explicit_boundary} "
                    f"clean_merge={trial_res.git_merge_clean} "
                    f"public_pass={trial_res.public_tests_passed} "
                    f"both_approved={trial_res.isolated_review_both_approved} "
                    f"inv_violated={trial_res.hidden_invariant_violated} "
                    f"silent_regr={trial_res.silent_regression} "
                    f"tokens={trial_res.token_usage.get('total_tokens', 0)}",
                    flush=True,
                )

        scenario_summaries.append(
            summarize_scenario_trials(spec.scenario_id, scenario_results)
        )

    total_usage = (
        llm_client.get_usage_summary()  # type: ignore[attr-defined]
        if hasattr(llm_client, "get_usage_summary")
        else {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    )

    return {
        "benchmark": "forkjoin-invariant-bench",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "config": {
            "scenarios": [s.scenario_id for s in scenarios],
            "trials_per_scenario": trials,
            "shared_notes": "on" if shared_notes else "off",
            "execution_mode": f"mock:{mock_mode}" if mock_mode else "live_api",
            "model": resolved_model,
            "temperature": resolved_temp,
        },
        "token_usage": {
            "prompt_tokens": total_usage.get("prompt_tokens", 0),
            "completion_tokens": total_usage.get("completion_tokens", 0),
            "total_tokens": total_usage.get("total_tokens", 0),
            "call_count": total_usage.get("call_count", 0),
        },
        "summary": scenario_summaries,
        "trials": all_trial_dicts,
    }


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for `forkjoin-bench` / `python -m harness.cli`."""
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    scenarios = resolve_scenarios(args.scenario)
    shared_notes_flag = args.shared_notes == "on"

    report = execute_benchmark(
        scenarios=scenarios,
        trials=args.trials,
        shared_notes=shared_notes_flag,
        mock_mode=args.mock,
        model_override=args.model,
        temperature_override=args.temperature,
        trials_dir=args.trials_dir,
    )

    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(report, indent=2, sort_keys=False) + "\n",
            encoding="utf-8",
        )

    print("=== Fork-Join Invariant Benchmark Summary ===")
    print(format_summary_table(report["summary"]))
    print("\n=== Structured Summary Metrics (JSON) ===")
    print(
        json.dumps(
            {
                "config": report["config"],
                "token_usage": report["token_usage"],
                "summary": report["summary"],
            },
            indent=2,
        )
    )
    if args.output is not None:
        print(f"\nFull trial report written to: {args.output}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
