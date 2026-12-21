"""CLI entry point: ``python -m app.evaluation``."""

from __future__ import annotations

import argparse
import sys

from app.evaluation.cases import EVAL_CASES
from app.evaluation.runner import (
    render_markdown,
    run_evaluation,
    write_json,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Run the Forma AI spec §16 evaluation harness and emit a scorecard."
        )
    )
    parser.add_argument(
        "--mode",
        choices=["offline", "live"],
        default="offline",
        help=(
            "offline: mock provider, no keys/network (default); "
            "live: use the configured AI_PROVIDER/AI_MODEL/AI_API_KEY"
        ),
    )
    parser.add_argument("--json", dest="json_path", help="write JSON scorecard to PATH")
    parser.add_argument(
        "--markdown", dest="markdown_path", help="write Markdown scorecard to PATH"
    )
    parser.add_argument(
        "--case",
        dest="case_ids",
        action="append",
        help="run only this golden case id (repeatable)",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=0.0,
        help="seconds to pause between cases (useful for free-tier rate limits)",
    )
    parser.add_argument(
        "--verbose", action="store_true", help="print per-case check details"
    )
    args = parser.parse_args(argv)

    selected = None
    if args.case_ids:
        known = {case.id for case in EVAL_CASES}
        unknown = [cid for cid in args.case_ids if cid not in known]
        if unknown:
            parser.error(
                f"unknown case id(s): {', '.join(unknown)}; "
                f"available: {', '.join(sorted(known))}"
            )
        wanted = set(args.case_ids)
        selected = [case for case in EVAL_CASES if case.id in wanted]

    scorecard = run_evaluation(mode=args.mode, cases=selected, delay=args.delay)
    counts = scorecard.check_counts()
    cases_passed = sum(1 for c in scorecard.cases if c.passed)
    print(
        f"Forma AI evaluation [{scorecard.mode}] provider={scorecard.provider} "
        f"model={scorecard.model}"
    )
    print(
        f"Cases: {cases_passed}/{len(scorecard.cases)} passed | "
        f"Checks: {counts['pass']} pass, {counts['fail']} fail, "
        f"{counts['skip']} skip"
    )
    for warning in scorecard.warnings:
        print(f"WARNING: {warning}", file=sys.stderr)
    for case in scorecard.cases:
        if args.verbose or not case.passed:
            for check in case.checks:
                if args.verbose or check.failed:
                    detail = f" — {check.detail}" if check.detail else ""
                    print(
                        f"  [{check.status.upper()}] {case.case_id} / "
                        f"{check.name} ({check.category}){detail}"
                    )
    print(f"Result: {'PASS' if scorecard.passed else 'FAIL'}")

    if args.json_path:
        write_json(scorecard, args.json_path)
        print(f"Wrote JSON scorecard: {args.json_path}")
    if args.markdown_path:
        with open(args.markdown_path, "w", encoding="utf-8") as fh:
            fh.write(render_markdown(scorecard))
        print(f"Wrote Markdown scorecard: {args.markdown_path}")

    return 0 if scorecard.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
