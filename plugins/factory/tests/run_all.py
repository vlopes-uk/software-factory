#!/usr/bin/env python3
"""Run the factory's tests: every test_* function in tests/test_*.py, in order, one line per test.

  python3 plugins/factory/tests/run_all.py                 all of them
  python3 plugins/factory/tests/run_all.py merge watch     only test_merge.py and test_watch.py
  python3 plugins/factory/tests/run_all.py gate:1/2        the first half of test_gate.py (for slow shells)

The tests make throwaway git repos, so they set their own git identity and never need yours.
Exit code 0 when everything passed.
"""
import importlib.util
import os
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
os.environ.setdefault("GIT_AUTHOR_NAME", "factory-tests")
os.environ.setdefault("GIT_AUTHOR_EMAIL", "tests@factory.invalid")
os.environ.setdefault("GIT_COMMITTER_NAME", "factory-tests")
os.environ.setdefault("GIT_COMMITTER_EMAIL", "tests@factory.invalid")
sys.path.insert(0, str(HERE))
import isolate  # noqa: E402,F401  never a real product, ~/.factory or Telegram


def load(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main(argv):
    picks = argv or [p.stem[5:] for p in sorted(HERE.glob("test_*.py"))]
    failed = total = 0
    for pick in picks:
        name, _, part = pick.partition(":")
        mod = load(HERE / f"test_{name}.py")
        fns = [(n, f) for n, f in vars(mod).items() if n.startswith("test_") and callable(f)]
        if part:
            i, n = (int(x) for x in part.split("/"))
            size = -(-len(fns) // n)
            fns = fns[(i - 1) * size:i * size]
        for fname, fn in fns:
            total += 1
            t0 = time.monotonic()
            saved = dict(os.environ)  # some tests set FACTORY_* / CLAUDE_PROJECT_DIR for in-process imports
            try:
                fn()
                print(f"ok    {name}.{fname} ({time.monotonic() - t0:.1f}s)", flush=True)
            except Exception:
                failed += 1
                print(f"FAIL  {name}.{fname}", flush=True)
                traceback.print_exc()
            finally:
                os.environ.clear()
                os.environ.update(saved)
    print(f"{total - failed}/{total} passed", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
