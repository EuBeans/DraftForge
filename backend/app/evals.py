"""Live agent evaluation: run scenario prompts through the real orchestrator and check outcomes.

Expectations are checked against the run status, the tools actually called and the published
drawing, never against model prose. Drawing expectations apply only to succeeded runs.
"""

import json
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import Field

from .agent.orchestrator import RunCoordinator, RunResult, RunStatus
from .config import FIXTURES
from .domain.drawing import Drawing, Requirements
from .domain.entities import Model
from .llm.base import LLMProvider

DEFAULT_CASES = FIXTURES / "agent-evals.json"


class Expectation(Model):
    status: list[RunStatus] = Field(default_factory=lambda: [RunStatus.SUCCEEDED], min_length=1)
    tools_called: list[str] = Field(default_factory=list)
    rooms_min: int | None = Field(default=None, ge=0)
    blocks_min: dict[str, int] = Field(default_factory=dict)
    max_model_calls: int | None = Field(default=None, ge=1)


class EvalCase(Model):
    id: str = Field(min_length=1, max_length=80)
    input: str
    requirements: str
    prompt: str = Field(min_length=1)
    expect: Expectation = Field(default_factory=Expectation)


class EvalSuite(Model):
    comment: str | None = Field(default=None, alias="_comment")
    cases: list[EvalCase] = Field(min_length=1)


class CaseReport(Model):
    id: str
    passed: bool
    failures: list[str]
    run: RunResult


def load_suite(path: Path) -> EvalSuite:
    return EvalSuite.model_validate_json(path.read_bytes())


def check(case: EvalCase, run: RunResult, drawing: Drawing | None) -> list[str]:
    expect = case.expect
    failures: list[str] = []
    if run.status not in expect.status:
        allowed = "/".join(s.value for s in expect.status)
        failures.append(f"status {run.status.value} (expected {allowed}): {run.summary}")
    called = {step.name for step in run.trace if step.kind == "tool"}
    failures += [f"tool {name} was never called" for name in expect.tools_called if name not in called]
    if expect.max_model_calls is not None and run.model_calls > expect.max_model_calls:
        failures.append(f"used {run.model_calls} model calls (max {expect.max_model_calls})")
    if run.status == RunStatus.SUCCEEDED:
        if drawing is None:
            failures.append("succeeded without a published drawing.json")
        else:
            if expect.rooms_min is not None and len(drawing.rooms) < expect.rooms_min:
                failures.append(f"{len(drawing.rooms)} room(s) (expected ≥ {expect.rooms_min})")
            counts = Counter(block.block_id for block in drawing.blocks)
            failures += [f"{counts[symbol]} × {symbol} (expected ≥ {minimum})"
                         for symbol, minimum in expect.blocks_min.items() if counts[symbol] < minimum]
    return failures


async def run_case(case: EvalCase, provider: LLMProvider, coordinator_args: dict,
                   fixtures: Path = FIXTURES) -> CaseReport:
    drawing = Drawing.model_validate_json((fixtures / case.input).read_bytes())
    requirements = Requirements.model_validate_json((fixtures / case.requirements).read_bytes())
    with TemporaryDirectory(prefix=f"draftforge-eval-{case.id}-") as scratch:
        output = Path(scratch) / "out"
        run = await RunCoordinator(provider, **coordinator_args).run(case.prompt, drawing, requirements, output)
        published = output / "drawing.json"
        result = Drawing.model_validate_json(published.read_bytes()) if published.is_file() else None
    failures = check(case, run, result)
    return CaseReport(id=case.id, passed=not failures, failures=failures, run=run)


def format_report(report: CaseReport, verbose: bool) -> str:
    run = report.run
    head = (f"{'PASS' if report.passed else 'FAIL'}  {report.id:<24} {run.status.value:<20} "
            f"model calls {run.model_calls:>2}  tool calls {run.tool_calls:>2}  "
            f"corrections {run.correction_rounds}")
    lines = [head, *(f"      ✗ {failure}" for failure in report.failures)]
    if verbose or not report.passed:
        for index, step in enumerate(run.trace, 1):
            mark = "·" if step.ok else "!"
            lines.append(f"      {index:>3} {mark} {step.kind:<5} {step.name:<20} {step.detail}")
    return "\n".join(lines)


def summary_line(reports: list[CaseReport]) -> str:
    passed = sum(r.passed for r in reports)
    calls = sum(r.run.model_calls for r in reports)
    return f"{passed}/{len(reports)} passed · {calls} model calls"


def write_report(path: Path, provider: LLMProvider, reports: list[CaseReport]) -> None:
    path.write_text(json.dumps({
        "provider": provider.provider_id,
        "model": provider.model_id,
        "passed": sum(r.passed for r in reports),
        "total": len(reports),
        "cases": [r.model_dump(mode="json") for r in reports],
    }, indent=2) + "\n")
