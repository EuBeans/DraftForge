import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from ezdxf.lldxf.const import DXFError

from .agent.orchestrator import (
    DEFAULT_DEADLINE_SECONDS,
    MAX_LOCAL_DEADLINE_SECONDS,
    InferencePolicy,
    RunCoordinator,
    RunLimits,
    RunStatus,
)
from .application.artifacts import publish_bundle
from .cad.blocks import catalog
from .config import FIXTURES
from .domain.drawing import Drawing, Requirements
from .domain.operations import Batch, working_copy
from .evals import DEFAULT_CASES, format_report, load_suite, run_case, summary_line, write_report
from .llm.factory import build_provider, load_provider_configs, with_run_deadline
from .llm.providers.fake import ScriptedProvider
from .validation.validator import InvalidDrawing, validate

WARNING = "Clearances, accessibility, egress, MEP, structure and regulatory compliance not evaluated."


def generate(source: Path, requirements: Path, output: Path, operations: Path | None = None):
    base = Drawing.model_validate_json(source.read_bytes())
    req = Requirements.model_validate_json(requirements.read_bytes())
    symbols = catalog()
    validate(base, req, symbols)
    drawing = base
    if operations is not None:
        drawing = working_copy(base, Batch.model_validate_json(operations.read_bytes()))
        validate(drawing, req, symbols)
    publish_bundle(drawing, req, symbols, output)


def _select_config(env, provider: str | None):
    """Pick one configured provider (AI_PROVIDERS / AI_PROVIDER), as the app's model picker does."""
    configs = load_provider_configs(env)
    if not configs:
        raise ValueError("Set AI_PROVIDERS (or AI_PROVIDER) to choose a provider")
    if provider is None:
        return configs[0]
    for config in configs:
        if config.provider == provider:
            return config
    raise ValueError(f"{provider} is not in AI_PROVIDERS ({', '.join(c.provider for c in configs)})")


def _live(args) -> int:
    policy = InferencePolicy.CLOUD_ALLOWED if args.allow_cloud else InferencePolicy.LOCAL_ONLY
    deadline = getattr(args, "deadline_seconds", DEFAULT_DEADLINE_SECONDS)
    try:
        config = with_run_deadline(_select_config(os.environ, args.provider), deadline)
        provider = build_provider(config, policy, os.environ)
    except ValueError as exc:
        print(f"Provider configuration refused: {exc}", file=sys.stderr)
        return 1
    status = asyncio.run(provider.health_check())
    if args.command == "eval" and status.available:
        return _eval(args, provider, policy, deadline)
    if args.command == "provider-health" or not status.available:
        print(json.dumps({"provider": config.provider, "model": config.model,
                          "policy": policy.value, **status.model_dump()}))
        return 0 if status.available else 1
    try:
        drawing = Drawing.model_validate_json(args.input.read_bytes())
        requirements = Requirements.model_validate_json(args.requirements.read_bytes())
        run = asyncio.run(RunCoordinator(
            provider, policy=policy, limits=RunLimits(deadline_seconds=deadline, output_limit=args.output_limit),
        ).run(args.prompt, drawing, requirements, args.output_dir))
    except (ValueError, OSError) as exc:
        print(f"Run failed: {exc}", file=sys.stderr)
        return 1
    print(run.model_dump_json())
    return 0 if run.status == RunStatus.SUCCEEDED else 1


def _eval(args, provider, policy, deadline) -> int:
    try:
        suite = load_suite(args.cases)
    except (ValueError, OSError) as exc:
        print(f"Eval cases refused: {exc}", file=sys.stderr)
        return 1
    cases = [case for case in suite.cases if not args.only or case.id in args.only]
    if not cases:
        print("No eval case matched --only", file=sys.stderr)
        return 1
    limits = RunLimits(deadline_seconds=deadline, output_limit=args.output_limit)
    print(f"Evaluating {provider.provider_id} · {provider.model_id} on {len(cases)} case(s)", flush=True)
    reports = []
    for case in cases:
        report = asyncio.run(run_case(case, provider, {"policy": policy, "limits": limits},
                                      fixtures=args.cases.parent))
        reports.append(report)
        print(format_report(report, args.verbose), flush=True)
    print(summary_line(reports))
    if args.report:
        write_report(args.report, provider, reports)
    return 0 if all(report.passed for report in reports) else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description="DraftForge offline CAD")
    commands = parser.add_subparsers(dest="command", required=True)
    cmd = commands.add_parser("generate")
    cmd.add_argument("--input", type=Path, required=True)
    cmd.add_argument("--requirements", type=Path, default=FIXTURES / "requirements.json")
    cmd.add_argument("--operations", type=Path)
    cmd.add_argument("--output-dir", type=Path, required=True)
    scripted = commands.add_parser(
        "run-scripted", help="Run the offline scripted workflow (not a natural-language model)"
    )
    scripted.add_argument("--input", type=Path, required=True)
    scripted.add_argument("--requirements", type=Path, default=FIXTURES / "requirements.json")
    scripted.add_argument("--script", type=Path, default=FIXTURES / "fake-entrance-run.json")
    scripted.add_argument("--prompt", default="Move the entrance 1 m left along the same wall.")
    scripted.add_argument("--output-dir", type=Path, required=True)
    health = commands.add_parser("provider-health", help="Check the configured AI provider")
    health.add_argument("--provider", help="Provider ID from AI_PROVIDERS (default: the first)")
    health.add_argument("--allow-cloud", action="store_true",
                        help="Explicitly authorize cloud inference (default LOCAL_ONLY)")
    live = commands.add_parser("run", help="Run the agent with the configured AI provider")
    live.add_argument("--input", type=Path, required=True)
    live.add_argument("--requirements", type=Path, default=FIXTURES / "requirements.json")
    live.add_argument("--prompt", required=True)
    live.add_argument("--output-dir", type=Path, required=True)
    live.add_argument("--provider", help="Provider ID from AI_PROVIDERS (default: the first)")
    live.add_argument("--allow-cloud", action="store_true",
                      help="Explicitly authorize cloud inference (default LOCAL_ONLY)")
    live.add_argument("--deadline-seconds", type=float, default=DEFAULT_DEADLINE_SECONDS,
                      help=f"Run deadline; above {DEFAULT_DEADLINE_SECONDS} s only for local "
                           f"providers (max {MAX_LOCAL_DEADLINE_SECONDS})")
    live.add_argument("--output-limit", type=int, default=2048,
                      help="Max output tokens per model call, including hidden thinking (max 8192)")
    evals = commands.add_parser(
        "eval", help="Run scenario prompts through the agent with the configured AI provider")
    evals.add_argument("--cases", type=Path, default=DEFAULT_CASES,
                       help="Scenario file; input/requirements paths are relative to it")
    evals.add_argument("--only", action="append", metavar="CASE_ID", help="Run only these case IDs")
    evals.add_argument("--verbose", action="store_true", help="Print the step trace of passing cases too")
    evals.add_argument("--report", type=Path, help="Write a JSON report with full traces")
    evals.add_argument("--provider", help="Provider ID from AI_PROVIDERS (default: the first)")
    evals.add_argument("--allow-cloud", action="store_true",
                       help="Explicitly authorize cloud inference (default LOCAL_ONLY)")
    evals.add_argument("--deadline-seconds", type=float, default=DEFAULT_DEADLINE_SECONDS)
    evals.add_argument("--output-limit", type=int, default=2048)
    args = parser.parse_args(argv)
    if args.command in ("provider-health", "run", "eval"):
        return _live(args)
    if args.command == "run-scripted":
        try:
            drawing = Drawing.model_validate_json(args.input.read_bytes())
            requirements = Requirements.model_validate_json(args.requirements.read_bytes())
            provider = ScriptedProvider.from_fixture(args.script)
            run = asyncio.run(RunCoordinator(provider).run(
                args.prompt, drawing, requirements, args.output_dir
            ))
        except (ValueError, OSError) as exc:
            print(f"Scripted run failed: {exc}", file=sys.stderr)
            return 1
        print(run.model_dump_json())
        return 0 if run.status == RunStatus.SUCCEEDED else 1
    try:
        generate(args.input, args.requirements, args.output_dir, args.operations)
    except InvalidDrawing as exc:
        print(json.dumps({"issues": [i.model_dump() for i in exc.issues]}), file=sys.stderr)
        return 1
    except (ValueError, OSError, DXFError) as exc:
        print(f"Generation failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"output": str(args.output_dir), "warnings": [WARNING]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
