"""Ejecuta cada prueba en su propio proceso, en paralelo: python run_tests.py"""
import os
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def ids(suite):
    for t in suite:
        if isinstance(t, unittest.TestSuite):
            yield from ids(t)
        else:
            yield t.id()


def run(test):
    p = subprocess.run([sys.executable, "-m", "unittest", test], cwd=ROOT,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    return test, p.returncode, p.stderr


if __name__ == "__main__":
    tests = sorted(ids(unittest.defaultTestLoader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))))
    with ThreadPoolExecutor(max(1, min(12, (os.cpu_count() or 2) // 2))) as ex:
        failed = [(t, err) for t, code, err in ex.map(run, tests) if code]
    for t, err in failed:
        print(f"FALLA {t}\n{err}")
    print(f"{len(tests) - len(failed)} de {len(tests)} pruebas correctas")
    sys.exit(bool(failed) or not tests)
