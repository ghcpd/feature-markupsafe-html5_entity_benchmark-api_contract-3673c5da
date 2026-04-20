"""Benchmark suite for MarkupSafe escape operations.

Supports two modes:
  - ``pyperf``: High-precision benchmarking via ``pyperf timeit`` subprocesses
    (default when pyperf is installed).
  - ``timeit``: In-process benchmarking using the stdlib ``timeit`` module.

Also provides escape output validation to verify that all escape
implementations produce consistent, correct results.

Usage::

    python bench.py                  # run full benchmark suite
    python bench.py --mode timeit    # use stdlib timeit instead of pyperf
    python bench.py --validate-only  # only run validation, skip timing
    python bench.py --json           # output results as JSON
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import timeit
import typing as t

# ---------------------------------------------------------------------------
# Benchmark input definitions
# ---------------------------------------------------------------------------

#: Each entry is ``(name, python_expression, description)``.  The expression
#: is evaluated to produce the benchmark input string.
BENCH_INPUTS: list[tuple[str, str, str]] = [
    ("short escape", '"<strong>Hello, World!</strong>"', "HTML tags requiring escape"),
    ("long escape", '"Hello, World!" * 1000', "repeated text with no special chars"),
    ("short plain", '"Hello, World!"', "short plain string, no escaping needed"),
    ("long plain", '"Hello, World!" * 1000', "long plain string, no escaping needed"),
    (
        "long suffix",
        '"<strong>Hello, World!</strong>" + "x" * 100_000',
        "short HTML prefix with long plain suffix",
    ),
    (
        "mixed entities",
        '"It\'s a \\"test\\" of <b>X&Y</b>"',
        "string with all five escapable characters",
    ),
    (
        "ampersand heavy",
        '"&" * 500',
        "many ampersands, worst case for entity expansion",
    ),
    (
        "single quotes",
        "\"'''\" * 200",
        "many single-quoted characters",
    ),
]

#: Characters and their expected HTML entity replacements (used for validation).
ESCAPE_ENTITIES: dict[str, str] = {
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    "'": "&apos;",
    '"': "&#34;",
}

# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------


def _build_expected(s: str) -> str:
    """Build the expected escaped string from *s* using :data:`ESCAPE_ENTITIES`."""
    # Ampersand must be replaced first to avoid double-escaping entities
    # introduced by other replacements.
    result = s.replace("&", ESCAPE_ENTITIES["&"])
    for char, entity in ESCAPE_ENTITIES.items():
        if char == "&":
            continue
        result = result.replace(char, entity)
    return result


def _count_escapable(s: str) -> dict[str, int]:
    """Return per-character counts of escapable characters in *s*."""
    counts: dict[str, int] = {}
    for ch in ESCAPE_ENTITIES:
        n = s.count(ch)
        if n:
            counts[ch] = n
    return counts


def _expansion_ratio(original: str, escaped: str) -> float:
    """Return the length ratio ``len(escaped) / len(original)``."""
    if not original:
        return 1.0
    return len(escaped) / len(original)


def validate_escape(
    implementations: dict[str, t.Callable[[str], str]],
    inputs: list[tuple[str, str, str]],
    *,
    verbose: bool = False,
) -> bool:
    """Validate that every implementation produces the expected output.

    Returns ``True`` when all validations pass, ``False`` otherwise.
    """
    all_ok = True
    for name, expr, _desc in inputs:
        s: str = eval(expr)  # noqa: S307
        expected = _build_expected(s)
        for impl_name, escape_fn in implementations.items():
            result = escape_fn(s)
            if result != expected:
                print(
                    f"FAIL [{impl_name}] {name!r}: "
                    f"expected {expected[:80]!r}... got {result[:80]!r}..."
                )
                all_ok = False
            elif verbose:
                stats = _count_escapable(s)
                ratio = _expansion_ratio(s, result)
                print(
                    f"  OK [{impl_name}] {name!r} "
                    f"(escapable={stats}, ratio={ratio:.2f})"
                )
    return all_ok


# ---------------------------------------------------------------------------
# Benchmarking
# ---------------------------------------------------------------------------


def _get_implementations() -> dict[str, t.Callable[[str], str]]:
    """Discover available escape implementations."""
    impls: dict[str, t.Callable[[str], str]] = {}
    try:
        from markupsafe._native import _escape_inner as native_escape

        impls["native"] = native_escape
    except ImportError:
        pass
    try:
        from markupsafe._speedups import _escape_inner as speedups_escape

        impls["speedups"] = speedups_escape
    except ImportError:
        pass
    return impls


def run_timeit_bench(
    implementations: dict[str, t.Callable[[str], str]],
    inputs: list[tuple[str, str, str]],
    *,
    number: int = 10_000,
    as_json: bool = False,
) -> list[dict[str, t.Any]]:
    """Run in-process benchmarks using :mod:`timeit` and return results."""
    results: list[dict[str, t.Any]] = []
    for name, expr, desc in inputs:
        s: str = eval(expr)  # noqa: S307
        stats = _count_escapable(s)
        for impl_name, escape_fn in implementations.items():
            elapsed = timeit.timeit(lambda: escape_fn(s), number=number)
            per_call_us = (elapsed / number) * 1_000_000
            escaped = escape_fn(s)
            ratio = _expansion_ratio(s, escaped)
            entry = {
                "name": name,
                "impl": impl_name,
                "desc": desc,
                "input_len": len(s),
                "output_len": len(escaped),
                "expansion_ratio": round(ratio, 4),
                "escapable_chars": stats,
                "total_time_s": round(elapsed, 6),
                "per_call_us": round(per_call_us, 3),
                "iterations": number,
            }
            results.append(entry)
            if not as_json:
                print(
                    f"{name:20s} {impl_name:10s}  "
                    f"{per_call_us:8.3f} µs/call  "
                    f"ratio={ratio:.2f}  "
                    f"in={len(s):>7d}  out={len(escaped):>7d}"
                )
    return results


def run_pyperf_bench(inputs: list[tuple[str, str, str]]) -> None:
    """Run high-precision benchmarks via ``pyperf timeit`` subprocesses."""
    for name, expr, _desc in inputs:
        for mod in "native", "speedups":
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pyperf",
                    "timeit",
                    "--name",
                    f"{name} {mod}",
                    "-s",
                    (
                        "import markupsafe\n"
                        f"from markupsafe._{mod} import _escape_inner\n"
                        "markupsafe._escape_inner = _escape_inner\n"
                        "from markupsafe import escape\n"
                        f"s = {expr}"
                    ),
                    "escape(s)",
                ]
            )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="MarkupSafe escape benchmarking and validation suite."
    )
    parser.add_argument(
        "--mode",
        choices=("pyperf", "timeit"),
        default="timeit",
        help="Benchmarking back-end (default: timeit).",
    )
    parser.add_argument(
        "--validate-only",
        action="store_true",
        help="Only run escape validation, skip benchmarking.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Output benchmark results as JSON.",
    )
    parser.add_argument(
        "--iterations",
        type=int,
        default=10_000,
        help="Number of iterations for timeit mode (default: 10000).",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Show per-input validation details.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    impls = _get_implementations()

    if not impls:
        print("ERROR: No escape implementations found.", file=sys.stderr)
        return 1

    # Always validate first
    print(f"Validating {len(impls)} implementation(s): {', '.join(impls)}...")
    ok = validate_escape(impls, BENCH_INPUTS, verbose=args.verbose)
    if not ok:
        print("Validation FAILED — some implementations produced unexpected output.")
        return 2

    print("Validation passed.\n")

    if args.validate_only:
        return 0

    # Run benchmarks
    if args.mode == "pyperf":
        run_pyperf_bench(BENCH_INPUTS)
    else:
        results = run_timeit_bench(
            impls,
            BENCH_INPUTS,
            number=args.iterations,
            as_json=args.as_json,
        )
        if args.as_json:
            print(json.dumps(results, indent=2))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
