"""Run every test file, each in its own Python process.

python tests/run_tests.py

A file passes when it exits with 0. The *_live.py files are left out: they need the
internet, and one needs an API key. Run those by hand.
"""

import concurrent.futures
import os
import pathlib
import subprocess
import sys

TESTS = pathlib.Path(__file__).resolve().parent
TIMEOUT_S = 600  # two files wait out dead connections and take over two minutes


def run(path: pathlib.Path) -> tuple[pathlib.Path, bool, str]:
    env = {**os.environ, "PYTHONPATH": str(TESTS.parent), "PYTHONUTF8": "1"}
    try:
        done = subprocess.run(
            [sys.executable, str(path)],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        return path, False, f"no result after {TIMEOUT_S} s"
    return path, done.returncode == 0, done.stdout + done.stderr


def main() -> int:
    files = [p for p in sorted(TESTS.glob("test_*.py")) if not p.stem.endswith("_live")]
    failed = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for path, ok, output in pool.map(run, files):
            print("ok  " if ok else "FAIL", path.name, flush=True)
            if not ok:
                failed.append(path.name)
                print(output, flush=True)
    print(f"\n{len(files) - len(failed)} of {len(files)} test files passed")
    return 1 if failed or not files else 0


if __name__ == "__main__":
    sys.exit(main())
