from __future__ import annotations

import argparse
import concurrent.futures
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass
class RunResult:
    index: int
    returncode: int
    elapsed_seconds: float
    log_path: Path
    output_path: Path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run multiple main.py audio generations in parallel.")
    parser.add_argument("--runs", type=int, default=10, help="Total number of generations to run.")
    parser.add_argument("--parallel", type=int, default=10, help="Maximum generations to run at the same time.")
    parser.add_argument("--input", default="input.txt", help="Input script passed to main.py.")
    parser.add_argument("--root-dir", default="stress_runs", help="Directory for all stress test outputs.")
    parser.add_argument("--dry-run", action="store_true", help="Print planned commands without calling Typecast.")
    return parser.parse_args()


def command_for_run(root: Path, index: int, input_path: str) -> tuple[list[str], Path, Path]:
    run_dir = root / f"run_{index:02d}"
    output_path = run_dir / "output.wav"
    chunks_dir = run_dir / "chunks"
    command = [
        sys.executable,
        "main.py",
        "--input",
        input_path,
        "--out",
        str(output_path),
        "--chunks-dir",
        str(chunks_dir),
    ]
    return command, run_dir, output_path


def run_one(root: Path, index: int, input_path: str) -> RunResult:
    command, run_dir, output_path = command_for_run(root, index, input_path)
    run_dir.mkdir(parents=True, exist_ok=True)
    log_path = run_dir / "run.log"

    started = time.monotonic()
    with log_path.open("w", encoding="utf-8") as log:
        log.write(f"Command: {' '.join(command)}\n\n")
        log.flush()
        process = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, text=True)

    return RunResult(
        index=index,
        returncode=process.returncode,
        elapsed_seconds=time.monotonic() - started,
        log_path=log_path,
        output_path=output_path,
    )


def main() -> int:
    args = parse_args()
    if args.runs < 1:
        raise ValueError("--runs must be at least 1.")
    if args.parallel < 1:
        raise ValueError("--parallel must be at least 1.")

    root = Path(args.root_dir)
    root.mkdir(parents=True, exist_ok=True)

    print(f"Planning {args.runs} runs with up to {args.parallel} parallel workers.")
    for index in range(1, args.runs + 1):
        command, _, output_path = command_for_run(root, index, args.input)
        print(f"{index:02d}: {' '.join(command)} -> {output_path}")

    if args.dry_run:
        print("Dry run only. No requests were sent.")
        return 0

    print("Starting stress test.")
    started = time.monotonic()
    failures = 0

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.parallel) as executor:
        futures = [executor.submit(run_one, root, index, args.input) for index in range(1, args.runs + 1)]
        for future in concurrent.futures.as_completed(futures):
            result = future.result()
            status = "OK" if result.returncode == 0 else "FAIL"
            if result.returncode != 0:
                failures += 1
            print(
                f"[{status}] run {result.index:02d} "
                f"exit={result.returncode} "
                f"time={result.elapsed_seconds:.1f}s "
                f"log={result.log_path} "
                f"out={result.output_path}",
                flush=True,
            )

    elapsed = time.monotonic() - started
    print(f"Finished {args.runs} runs in {elapsed:.1f}s. Failures: {failures}.")
    return 1 if failures else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("Interrupted.")
        raise SystemExit(130)
