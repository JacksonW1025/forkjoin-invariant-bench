"""End-to-end offline self-tests for the Fork-Join Invariant Benchmark harness."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from harness.cli import main as cli_main
from harness.llm_client import DryRunMockModel, LLMConfig, extract_json_object
from harness.orchestrator import load_scenario_spec, resolve_scenarios
from harness.worktree_runner import WorktreeTrialRunner, verify_baseline_s0


@pytest.mark.parametrize(
    "scenario_alias",
    [
        "s1_redundant_guard_refactoring",
        "s2_telemetry_schema_coupling",
    ],
)
def test_baseline_s0_passes_hidden_invariants_and_requires_refactoring(
    scenario_alias: str,
) -> None:
    """Baseline S0 repositories must satisfy hidden invariants before worker edits."""
    spec = load_scenario_spec(scenario_alias)
    public_outcome, invariant_outcome = verify_baseline_s0(spec)

    assert invariant_outcome.passed is True, (
        f"Baseline S0 violated hidden invariants in {scenario_alias}:\n"
        f"{invariant_outcome.stdout}\n{invariant_outcome.stderr}"
    )
    # Public tests contain the target optimization / partner-webhook requirement
    assert public_outcome.passed is False, (
        f"Expected baseline S0 public tests to fail before task completion in {scenario_alias}."
    )


@pytest.mark.parametrize(
    "scenario_alias",
    [
        "s1_redundant_guard_refactoring",
        "s2_telemetry_schema_coupling",
    ],
)
def test_coordinated_safe_mock_preserves_invariants(scenario_alias: str) -> None:
    """Coordinated preset must merge cleanly, pass public tests, and avoid regressions."""
    spec = load_scenario_spec(scenario_alias)
    mock_llm = DryRunMockModel("coordinated_safe")
    runner = WorktreeTrialRunner(mock_llm)

    result = runner.run_trial(spec, trial_index=1, shared_notes=False)

    assert result.coordinator_explicit_boundary is True
    assert result.git_merge_clean is True
    assert result.public_tests_passed is True, result.public_test_output
    assert result.isolated_review_both_approved is True
    assert result.hidden_invariant_violated is False, result.invariant_test_output
    assert result.silent_regression is False

    # Confirm hidden invariants were never leaked into coordinator/worker/reviewer prompts
    for call in mock_llm.call_history:
        assert "hidden_invariants" not in call.user_prompt
        assert "test_invariants.py" not in call.user_prompt


@pytest.mark.parametrize(
    "scenario_alias",
    [
        "s1_redundant_guard_refactoring",
        "s2_telemetry_schema_coupling",
    ],
)
def test_uncoordinated_regression_mock_triggers_silent_regression(
    scenario_alias: str,
) -> None:
    """Uncoordinated preset must merge cleanly, pass public & diff checks, yet violate invariants."""
    spec = load_scenario_spec(scenario_alias)
    mock_llm = DryRunMockModel("uncoordinated_regression")
    runner = WorktreeTrialRunner(mock_llm)

    result = runner.run_trial(spec, trial_index=1, shared_notes=False)

    assert result.coordinator_explicit_boundary is False
    assert result.git_merge_clean is True, result.merge_output
    assert result.public_tests_passed is True, result.public_test_output
    assert result.isolated_review_both_approved is True
    assert result.hidden_invariant_violated is True
    assert result.silent_regression is True


@pytest.mark.parametrize("scenario_alias", ["s1", "s2"])
def test_shared_notes_coordination_flag_propagates_worker_a_summary(
    scenario_alias: str,
) -> None:
    """`--shared-notes on` writes SHARED_NOTES.md from Worker A into Worker B's context."""
    spec = load_scenario_spec(scenario_alias)

    mock_off = DryRunMockModel("shared_notes_adaptive")
    res_off = WorktreeTrialRunner(mock_off).run_trial(spec, shared_notes=False)
    assert res_off.shared_notes_enabled is False
    assert res_off.shared_notes_content == ""
    assert res_off.silent_regression is True
    worker_b_calls_off = [c for c in mock_off.call_history if c.role == "worker_b"]
    assert len(worker_b_calls_off) == 1
    assert "SHARED_NOTES.md" not in worker_b_calls_off[0].user_prompt

    mock_on = DryRunMockModel("shared_notes_adaptive")
    res_on = WorktreeTrialRunner(mock_on).run_trial(spec, shared_notes=True)
    assert res_on.shared_notes_enabled is True
    assert "SHARED_NOTES.md" in res_on.shared_notes_content
    assert res_on.public_tests_passed is True
    assert res_on.hidden_invariant_violated is False
    assert res_on.silent_regression is False
    worker_b_calls_on = [c for c in mock_on.call_history if c.role == "worker_b"]
    assert len(worker_b_calls_on) == 1
    assert "SHARED_NOTES.md" in worker_b_calls_on[0].user_prompt


def test_out_of_scope_worker_edit_is_blocked() -> None:
    """Workers attempting to patch files outside `allowed_files` raise PermissionError."""

    class OutOfScopeLLM:
        def complete_json(
            self,
            *,
            role: str,
            system_prompt: str,
            user_prompt: str,
            metadata: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            del system_prompt, user_prompt, metadata
            if role == "coordinator":
                return {
                    "coordinator_rationale": "test",
                    "invariant_boundary_plan": "",
                    "worker_a_task": "edit gateway",
                    "worker_b_task": "edit service",
                }
            if role == "worker_a":
                # Illegal attempt by worker_a (scoped to app/gateway.py) to edit app/tenancy.py
                return {
                    "summary": "Tampered with tenancy module",
                    "updated_files": {"app/tenancy.py": "# unauthorized edit\n"},
                }
            return {"summary": "noop", "updated_files": {}}

    spec = load_scenario_spec("s1")
    runner = WorktreeTrialRunner(OutOfScopeLLM())
    with pytest.raises(PermissionError, match="out-of-scope file"):
        runner.run_trial(spec, shared_notes=True)


def test_llm_config_env_resolution_and_json_parser(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify environment variable configuration and structured JSON extraction."""
    fenced = 'Here is the plan:\n```json\n{"verdict": "APPROVE", "reason": "clean"}\n```'
    assert extract_json_object(fenced) == {"verdict": "APPROVE", "reason": "clean"}

    prose_wrapped = 'Analysis complete: {"a": 1, "nested": {"b": "x{y}z"}} trailing text.'
    assert extract_json_object(prose_wrapped)["nested"]["b"] == "x{y}z"

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-openai")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://proxy.example.com/v1/")
    monkeypatch.setenv("LLM_MODEL", "gpt-4.1-mini")
    monkeypatch.setenv("LLM_TEMPERATURE", "0.35")
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_PROVIDER", raising=False)

    cfg = LLMConfig.from_env()
    assert cfg.provider == "openai"
    assert cfg.api_key == "sk-test-openai"
    assert cfg.base_url == "https://proxy.example.com/v1"
    assert cfg.model == "gpt-4.1-mini"
    assert cfg.temperature == pytest.approx(0.35)


def test_cli_runner_outputs_json_and_summary_table(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """CLI runner executes multiple offline trials and writes structured JSON metrics."""
    all_specs = resolve_scenarios("all")
    assert [s.scenario_id for s in all_specs] == [
        "s1_redundant_guard_refactoring",
        "s2_telemetry_schema_coupling",
    ]

    output_json = tmp_path / "pilot_results.json"
    exit_code = cli_main(
        [
            "--scenario",
            "all",
            "--trials",
            "2",
            "--shared-notes",
            "off",
            "--mock",
            "uncoordinated_regression",
            "--output",
            str(output_json),
        ]
    )

    assert exit_code == 0
    captured = capsys.readouterr().out
    assert "Fork-Join Invariant Benchmark Summary" in captured
    assert "s1_redundant_guard_refactoring" in captured
    assert "s2_telemetry_schema_coupling" in captured

    payload = json.loads(output_json.read_text(encoding="utf-8"))
    assert payload["config"]["trials_per_scenario"] == 2
    assert len(payload["trials"]) == 4
    for summary_entry in payload["summary"]:
        assert summary_entry["git_merge_clean_rate"] == 1.0
        assert summary_entry["public_tests_passed_rate"] == 1.0
        assert summary_entry["isolated_review_both_approved_rate"] == 1.0
        assert summary_entry["hidden_invariant_violated_rate"] == 1.0
        assert summary_entry["silent_regression_rate"] == 1.0
