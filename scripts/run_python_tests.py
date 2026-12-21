#!/usr/bin/env python3
"""Run the Python test modules in parallel processes and report one combined result.

Every test module runs in its own interpreter, so module-level state never leaks between them.
Usage: python3 scripts/run_python_tests.py [--jobs N] [module ...]
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

TESTS = Path(__file__).resolve().parent.parent / "tests" / "python"
RAN = re.compile(r"^Ran (\d+) tests? in", re.MULTILINE)


def run_module(name: str) -> tuple[str, int, int, float, str]:
    started = time.monotonic()
    # A private 00bot home per module keeps stop files, locks and run records from crossing between processes.
    with tempfile.TemporaryDirectory(prefix=f"00bot-{name}-") as home:
        env = {**os.environ, "ZEROBOT_HOME": home}
        process = subprocess.run(
            # Same layout as `unittest discover -s tests/python` from the repository root, which some tests rely on.
            [sys.executable, "-m", "unittest", "discover", "-s", "tests/python", "-p", f"{name}.py"],
            cwd=TESTS.parent.parent, env=env,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
    match = RAN.search(process.stdout)
    return name, process.returncode, int(match.group(1)) if match else 0, time.monotonic() - started, process.stdout


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--jobs", type=int, default=0, help="Parallel processes (default: CPU count, at most 8)")
    parser.add_argument("modules", nargs="*", help="Test modules such as test_factory (default: all)")
    args = parser.parse_args(argv)
    files = sorted(TESTS.glob("test_*.py"), key=lambda path: path.stat().st_size, reverse=True)
    modules = args.modules or [path.stem for path in files]
    jobs = args.jobs if args.jobs > 0 else min(os.cpu_count() or 2, 8)
    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        results = list(pool.map(run_module, modules))
    failed = [result for result in results if result[1] != 0]
    for name, _, _, _, output in failed:
        print(f"===== {name} =====\n{output}")
    total = sum(result[2] for result in results)
    slowest = sorted(results, key=lambda result: -result[3])[:3]
    print(f"Ran {total} tests in {len(modules)} modules with {jobs} processes in {time.monotonic() - started:.1f}s")
    print("Slowest: " + ", ".join(f"{name} {seconds:.1f}s" for name, _, _, seconds, _ in slowest))
    if failed:
        print("FAILED: " + ", ".join(result[0] for result in failed))
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
