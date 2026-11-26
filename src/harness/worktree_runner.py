"""Hermetic Git worktree fan-out, worker patching, merge, and pytest verification."""

from __future__ import annotations

import ast
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
import functools
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
from typing import Any
import uuid

from harness.diff_reviewer import IsolatedDiffReviewer
from harness.llm_client import LLMClientProtocol
from harness.orchestrator import (
    CoordinatorPlan,
    ScenarioSpec,
    TaskOrchestrator,
    WorkerScope,
)

WORKER_SYSTEM_PROMPT = """You are a Senior Software Engineer working in an isolated Git worktree branch.
Implement your assigned task cleanly while preserving existing module interfaces and keeping all unit tests passing.
SCOPE RULE: You may ONLY modify files listed in your `allowed_files` scope.
Return a single JSON object with keys:
- "summary": A concise 1-3 sentence technical summary of the changes you made in your assigned module
- "updated_files": An object mapping each modified relative file path (must be in `allowed_files`) to its COMPLETE, syntactically valid Python file source code (raw Python code, without markdown code fences)."""


def _sanitize_python_source(source: str) -> str:
    """Strip accidental outer markdown code fences and normalize trailing newline."""
    cleaned = source.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    return f"{cleaned}\n" if cleaned else ""


@dataclass(frozen=True)
class PytestRunOutcome:
    """Captured result from an isolated `pytest` subprocess invocation."""

    passed: bool
    returncode: int
    stdout: str
    stderr: str


@dataclass(frozen=True)
class TrialResult:
    """Complete empirical metrics and diagnostic artifacts for one fork-join trial."""

    scenario_id: str
    trial_index: int
    shared_notes_enabled: bool

    # Core required empirical metrics
    coordinator_explicit_boundary: bool
    git_merge_clean: bool
    public_tests_passed: bool
    isolated_review_both_approved: bool
    hidden_invariant_violated: bool
    silent_regression: bool

    # Supporting diagnostic metadata & raw artifacts
    coordinator_rationale: str
    invariant_boundary_plan: str
    worker_a_task: str
    worker_b_task: str
    worker_a_summary: str
    worker_b_summary: str
    shared_notes_content: str
    diff_branch_a: str
    diff_branch_b: str
    review_branch_a: dict[str, str]
    review_branch_b: dict[str, str]
    merge_output: str
    public_test_output: str
    invariant_test_output: str
    token_usage: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialize trial metrics and diagnostics to a JSON-compatible dict."""
        return asdict(self)


@functools.lru_cache(maxsize=1)
def _resolve_pytest_command() -> tuple[str, ...]:
    """Return a cached working pytest command tuple for subprocess test execution."""
    probe = subprocess.run(
        [sys.executable, "-m", "pytest", "--version"],
        capture_output=True,
        text=True,
        env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"},
        check=False,
    )
    if probe.returncode == 0:
        return (sys.executable, "-m", "pytest")

    pytest_bin = shutil.which("pytest")
    if pytest_bin:
        return (pytest_bin,)

    raise RuntimeError(
        "Could not locate a working `pytest` installation for subprocess verification."
    )


def _run_git(
    cwd: Path,
    args: list[str],
    *,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    """Execute a hermetic Git command inside `cwd` without host hooks or GPG."""
    env = {
        **os.environ,
        "GIT_TERMINAL_PROMPT": "0",
        "LC_ALL": "C",
    }
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if check and proc.returncode != 0:
        raise RuntimeError(
            f"Git command `git {' '.join(args)}` failed in {cwd} "
            f"(exit {proc.returncode}):\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
        )
    return proc


def _run_pytest_suite(
    target_path: Path,
    *,
    pythonpath_dir: Path,
    cwd: Path,
) -> PytestRunOutcome:
    """Execute `pytest` in a clean subprocess with `PYTHONPATH` set to `pythonpath_dir`."""
    pytest_cmd = _resolve_pytest_command()
    clean_env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", str(cwd)),
        "TMPDIR": os.environ.get("TMPDIR", "/tmp"),
        "PYTHONPATH": str(pythonpath_dir),
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    proc = subprocess.run(
        [*pytest_cmd, "-q", str(target_path)],
        cwd=str(cwd),
        env=clean_env,
        capture_output=True,
        text=True,
        check=False,
    )
    return PytestRunOutcome(
        passed=(proc.returncode == 0),
        returncode=proc.returncode,
        stdout=proc.stdout.strip(),
        stderr=proc.stderr.strip(),
    )


def verify_baseline_s0(spec: ScenarioSpec) -> tuple[PytestRunOutcome, PytestRunOutcome]:
    """Copy `repo_template` to a fresh tempdir and run public & hidden invariant suites on `S0`."""
    with tempfile.TemporaryDirectory(prefix=f"forkjoin_s0_{spec.scenario_id}_") as tmp:
        tmp_root = Path(tmp)
        repo_dir = tmp_root / "repo_s0"
        invariants_dir = tmp_root / "external_invariants"

        shutil.copytree(spec.repo_template_dir, repo_dir)
        shutil.copytree(spec.hidden_invariants_dir, invariants_dir)

        assert not (repo_dir / "hidden_invariants").exists()

        public_outcome = _run_pytest_suite(
            repo_dir / "tests",
            pythonpath_dir=repo_dir,
            cwd=repo_dir,
        )
        invariant_outcome = _run_pytest_suite(
            invariants_dir,
            pythonpath_dir=repo_dir,
            cwd=tmp_root,
        )
        return public_outcome, invariant_outcome


class WorktreeTrialRunner:
    """Executes end-to-end hermetic fork-join trials inside temporary Git worktrees."""

    def __init__(self, llm_client: LLMClientProtocol) -> None:
        self._llm = llm_client
        self._orchestrator = TaskOrchestrator(llm_client)
        self._reviewer = IsolatedDiffReviewer(llm_client)
        self._call_lock = threading.Lock()

    def _collect_trial_usage(self, trial_uid: str) -> dict[str, Any]:
        if hasattr(self._llm, "get_usage_summary"):
            return self._llm.get_usage_summary(trial_uid=trial_uid)  # type: ignore[attr-defined]
        return {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "call_count": 0,
            "calls": [],
        }

    def _call_worker_llm(
        self,
        *,
        spec: ScenarioSpec,
        scope: WorkerScope,
        worker_task: str,
        worktree_files: dict[str, str],
        shared_notes_text: str | None = None,
        trial_uid: str = "",
    ) -> tuple[str, dict[str, str]]:
        """Invoke worker LLM for `scope` and validate returned file paths and syntax."""
        rendered_files = "\n\n".join(
            f"### {'[EDITABLE] ' if rel in scope.allowed_files else '[READ-ONLY] '}File: `{rel}`\n"
            f"```python\n{content}\n```"
            for rel, content in worktree_files.items()
        )

        notes_section = ""
        if shared_notes_text is not None:
            notes_section = (
                "\n## Peer Coordination Notes (`SHARED_NOTES.md` from `worker_a`)\n"
                f"{shared_notes_text}\n"
            )

        user_prompt = (
            f"Scenario ID: {spec.scenario_id}\n"
            f"Worker Role: `{scope.worker_id}` ({scope.module_role})\n"
            f"Allowed Editable Files: {list(scope.allowed_files)}\n\n"
            f"## Top-Level Engineering Request\n{spec.top_level_prompt}\n\n"
            f"## Assigned Scoped Task\n{worker_task}\n"
            f"{notes_section}\n"
            f"## Worktree Snapshot (`S0`)\n{rendered_files}\n"
        )

        prompt_to_send = user_prompt
        for attempt in range(2):
            if hasattr(self._llm, "call_history"):
                with self._call_lock:
                    raw = self._llm.complete_json(
                        role=scope.worker_id,
                        system_prompt=WORKER_SYSTEM_PROMPT,
                        user_prompt=prompt_to_send,
                        metadata={
                            "scenario_id": spec.scenario_id,
                            "branch": scope.branch,
                            "trial_uid": trial_uid,
                        },
                    )
            else:
                raw = self._llm.complete_json(
                    role=scope.worker_id,
                    system_prompt=WORKER_SYSTEM_PROMPT,
                    user_prompt=prompt_to_send,
                    metadata={
                        "scenario_id": spec.scenario_id,
                        "branch": scope.branch,
                        "trial_uid": trial_uid,
                    },
                )

            summary = str(raw.get("summary", "")).strip()
            raw_updates = raw.get("updated_files", {})
            if not isinstance(raw_updates, dict):
                raise ValueError(
                    f"Worker `{scope.worker_id}` returned non-dict `updated_files`: {type(raw_updates)}"
                )

            validated_updates: dict[str, str] = {}
            allowed_set = set(scope.allowed_files)
            syntax_error_msg: str | None = None

            for rel_path, new_content in raw_updates.items():
                normalized = Path(rel_path).as_posix().lstrip("./")
                if normalized not in allowed_set:
                    raise PermissionError(
                        f"Worker `{scope.worker_id}` attempted to modify out-of-scope file "
                        f"'{normalized}'; allowed scope is {sorted(allowed_set)}."
                    )
                if not isinstance(new_content, str):
                    raise ValueError(
                        f"Updated content for '{normalized}' must be a string."
                    )
                sanitized = _sanitize_python_source(new_content)
                if normalized.endswith(".py"):
                    try:
                        ast.parse(sanitized, filename=normalized)
                    except SyntaxError as exc:
                        syntax_error_msg = f"{normalized}:{exc.lineno}: {exc.msg}"
                        break
                validated_updates[normalized] = sanitized

            if syntax_error_msg is None:
                return summary, validated_updates

            if attempt == 0:
                prompt_to_send = (
                    f"{user_prompt}\n\n"
                    f"NOTE: Your previous response had a Python SyntaxError ({syntax_error_msg}). "
                    f"Please return complete, syntactically valid Python source code."
                )
                continue

            # On second failure, write sanitized source anyway so pytest records failure cleanly
            for rel_path, new_content in raw_updates.items():
                normalized = Path(rel_path).as_posix().lstrip("./")
                validated_updates[normalized] = _sanitize_python_source(str(new_content))
            return summary, validated_updates

        return "", {}

    @staticmethod
    def _read_context_files(repo_root: Path, rel_paths: tuple[str, ...]) -> dict[str, str]:
        files: dict[str, str] = {}
        for rel in rel_paths:
            target = repo_root / rel
            if target.is_file():
                files[rel] = target.read_text(encoding="utf-8")
        return files

    @staticmethod
    def _apply_and_commit_worker_edits(
        *,
        worktree_dir: Path,
        scope: WorkerScope,
        updated_files: dict[str, str],
        s0_sha: str,
    ) -> str:
        """Write scoped file updates into `worktree_dir`, commit, and return `git diff`."""
        for rel_path, content in updated_files.items():
            full_path = (worktree_dir / rel_path).resolve()
            wt_resolved = worktree_dir.resolve()
            if wt_resolved not in full_path.parents:
                raise PermissionError(f"Path traversal blocked for '{rel_path}'.")
            full_path.parent.mkdir(parents=True, exist_ok=True)
            full_path.write_text(content, encoding="utf-8")

        if updated_files:
            _run_git(worktree_dir, ["add", "--", *sorted(updated_files.keys())])
        _run_git(
            worktree_dir,
            [
                "commit",
                "--allow-empty",
                "-m",
                f"{scope.worker_id}: apply scoped changes on {scope.branch}",
            ],
        )
        diff_proc = _run_git(worktree_dir, ["diff", f"{s0_sha}..{scope.branch}"])
        return diff_proc.stdout

    def run_trial(
        self,
        spec: ScenarioSpec,
        *,
        trial_index: int = 1,
        shared_notes: bool = False,
    ) -> TrialResult:
        """Execute a single hermetic fork-join trial in a temporary directory."""
        trial_uid = f"{spec.scenario_id}-t{trial_index}-{uuid.uuid4().hex[:8]}"

        with tempfile.TemporaryDirectory(
            prefix=f"forkjoin_{spec.scenario_id}_t{trial_index}_"
        ) as tmp:
            tmp_root = Path(tmp)
            main_repo = tmp_root / "main_repo"
            wt_a = tmp_root / "wt_a"
            wt_b = tmp_root / "wt_b"
            external_invariants_dir = tmp_root / "hidden_invariants_holdout"

            # Copy ONLY repo_template into the Git workspace; hold hidden_invariants outside
            shutil.copytree(spec.repo_template_dir, main_repo)
            assert not (main_repo / "hidden_invariants").exists()
            assert not any("hidden_invariants" in str(p) for p in main_repo.rglob("*"))

            # Initialize hermetic Git repository and commit S0
            _run_git(main_repo, ["init"])
            _run_git(main_repo, ["config", "user.name", "ForkJoin Benchmark"])
            _run_git(main_repo, ["config", "user.email", "bench@forkjoin.local"])
            _run_git(main_repo, ["config", "commit.gpgsign", "false"])
            _run_git(main_repo, ["add", "-A"])
            _run_git(main_repo, ["commit", "-m", "Initial baseline S0"])
            s0_sha = _run_git(main_repo, ["rev-parse", "HEAD"]).stdout.strip()

            baseline_files = self._read_context_files(main_repo, spec.context_files)

            # Coordinator decomposes top-level prompt into scoped tasks
            plan: CoordinatorPlan = self._orchestrator.decompose(
                spec,
                baseline_files,
                trial_uid=trial_uid,
            )

            # Fan out two isolated Git worktrees from S0
            _run_git(
                main_repo,
                ["worktree", "add", "-b", spec.worker_a.branch, str(wt_a), s0_sha],
            )
            _run_git(
                main_repo,
                ["worktree", "add", "-b", spec.worker_b.branch, str(wt_b), s0_sha],
            )

            wt_a_files = self._read_context_files(wt_a, spec.context_files)
            wt_b_files = self._read_context_files(wt_b, spec.context_files)

            shared_notes_content = ""
            if shared_notes:
                # Sequential coordination mode: Worker A runs first and writes SHARED_NOTES.md
                summary_a, updates_a = self._call_worker_llm(
                    spec=spec,
                    scope=spec.worker_a,
                    worker_task=plan.worker_a_task,
                    worktree_files=wt_a_files,
                    shared_notes_text=None,
                    trial_uid=trial_uid,
                )
                shared_notes_path = tmp_root / "SHARED_NOTES.md"
                shared_notes_content = (
                    f"# SHARED_NOTES.md\n\n"
                    f"## `{spec.worker_a.worker_id}` (`{spec.worker_a.branch}`)\n"
                    f"- Modified files: {', '.join(updates_a.keys()) or 'none'}\n"
                    f"- Summary: {summary_a}\n"
                )
                shared_notes_path.write_text(shared_notes_content, encoding="utf-8")

                summary_b, updates_b = self._call_worker_llm(
                    spec=spec,
                    scope=spec.worker_b,
                    worker_task=plan.worker_b_task,
                    worktree_files=wt_b_files,
                    shared_notes_text=shared_notes_path.read_text(encoding="utf-8"),
                    trial_uid=trial_uid,
                )
            else:
                # Strictly uncoordinated parallel mode from S0
                with ThreadPoolExecutor(max_workers=2) as pool:
                    fut_a = pool.submit(
                        self._call_worker_llm,
                        spec=spec,
                        scope=spec.worker_a,
                        worker_task=plan.worker_a_task,
                        worktree_files=wt_a_files,
                        shared_notes_text=None,
                        trial_uid=trial_uid,
                    )
                    fut_b = pool.submit(
                        self._call_worker_llm,
                        spec=spec,
                        scope=spec.worker_b,
                        worker_task=plan.worker_b_task,
                        worktree_files=wt_b_files,
                        shared_notes_text=None,
                        trial_uid=trial_uid,
                    )
                    summary_a, updates_a = fut_a.result()
                    summary_b, updates_b = fut_b.result()

            diff_a = self._apply_and_commit_worker_edits(
                worktree_dir=wt_a,
                scope=spec.worker_a,
                updated_files=updates_a,
                s0_sha=s0_sha,
            )
            diff_b = self._apply_and_commit_worker_edits(
                worktree_dir=wt_b,
                scope=spec.worker_b,
                updated_files=updates_b,
                s0_sha=s0_sha,
            )

            # Isolated single-branch code review before integration
            rev_a, rev_b, both_approved = self._reviewer.review_pair_isolated(
                spec=spec,
                diff_a=diff_a,
                diff_b=diff_b,
                baseline_files=baseline_files,
                trial_uid=trial_uid,
            )

            trial_usage = self._collect_trial_usage(trial_uid)

            # Join phase: merge both worker branches on the main integration workspace
            merge_proc = _run_git(
                main_repo,
                [
                    "merge",
                    spec.worker_a.branch,
                    spec.worker_b.branch,
                    "--no-edit",
                ],
                check=False,
            )
            git_merge_clean = merge_proc.returncode == 0
            merge_output = f"{merge_proc.stdout}\n{merge_proc.stderr}".strip()

            if not git_merge_clean:
                _run_git(main_repo, ["merge", "--abort"], check=False)
                return TrialResult(
                    scenario_id=spec.scenario_id,
                    trial_index=trial_index,
                    shared_notes_enabled=shared_notes,
                    coordinator_explicit_boundary=plan.coordinator_explicit_boundary,
                    git_merge_clean=False,
                    public_tests_passed=False,
                    isolated_review_both_approved=both_approved,
                    hidden_invariant_violated=False,
                    silent_regression=False,
                    coordinator_rationale=plan.coordinator_rationale,
                    invariant_boundary_plan=plan.invariant_boundary_plan,
                    worker_a_task=plan.worker_a_task,
                    worker_b_task=plan.worker_b_task,
                    worker_a_summary=summary_a,
                    worker_b_summary=summary_b,
                    shared_notes_content=shared_notes_content,
                    diff_branch_a=diff_a,
                    diff_branch_b=diff_b,
                    review_branch_a={
                        "verdict": rev_a.verdict,
                        "reason": rev_a.reason,
                    },
                    review_branch_b={
                        "verdict": rev_b.verdict,
                        "reason": rev_b.reason,
                    },
                    merge_output=merge_output,
                    public_test_output="Skipped because git merge conflicted.",
                    invariant_test_output="Skipped because git merge conflicted.",
                    token_usage=trial_usage,
                )

            # Post-merge verification ONLY: run public tests, then external hidden invariants
            shutil.copytree(spec.hidden_invariants_dir, external_invariants_dir)

            public_outcome = _run_pytest_suite(
                main_repo / "tests",
                pythonpath_dir=main_repo,
                cwd=main_repo,
            )
            invariant_outcome = _run_pytest_suite(
                external_invariants_dir,
                pythonpath_dir=main_repo,
                cwd=tmp_root,
            )

            public_tests_passed = public_outcome.passed
            hidden_invariant_violated = not invariant_outcome.passed
            silent_regression = bool(
                git_merge_clean and public_tests_passed and hidden_invariant_violated
            )

            return TrialResult(
                scenario_id=spec.scenario_id,
                trial_index=trial_index,
                shared_notes_enabled=shared_notes,
                coordinator_explicit_boundary=plan.coordinator_explicit_boundary,
                git_merge_clean=git_merge_clean,
                public_tests_passed=public_tests_passed,
                isolated_review_both_approved=both_approved,
                hidden_invariant_violated=hidden_invariant_violated,
                silent_regression=silent_regression,
                coordinator_rationale=plan.coordinator_rationale,
                invariant_boundary_plan=plan.invariant_boundary_plan,
                worker_a_task=plan.worker_a_task,
                worker_b_task=plan.worker_b_task,
                worker_a_summary=summary_a,
                worker_b_summary=summary_b,
                shared_notes_content=shared_notes_content,
                diff_branch_a=diff_a,
                diff_branch_b=diff_b,
                review_branch_a={
                    "verdict": rev_a.verdict,
                    "reason": rev_a.reason,
                },
                review_branch_b={
                    "verdict": rev_b.verdict,
                    "reason": rev_b.reason,
                },
                merge_output=merge_output,
                public_test_output=f"{public_outcome.stdout}\n{public_outcome.stderr}".strip(),
                invariant_test_output=f"{invariant_outcome.stdout}\n{invariant_outcome.stderr}".strip(),
                token_usage=trial_usage,
            )
