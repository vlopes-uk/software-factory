"""Keeps the tests on their own throwaway repos, never a real product. Imported first by every test file.

gate.repo_root() prefers CLAUDE_PROJECT_DIR over the working directory, and a Claude Code session sets it to the
product repo: inherited, it sends the tests' `gate` calls (init, approve, change requests...) to the real factory.
FACTORY_HOME and FACTORY_METRICS_DIR default to the real ~/.factory (run lock, pause, metrics); FACTORY_TG_FIXTURE
keeps Telegram offline. Tests that need any of these set their own values on top.
"""
import os
import tempfile
from pathlib import Path

LEAKS = ("CLAUDE_PROJECT_DIR",)

for _k in LEAKS:
    os.environ.pop(_k, None)
HOME = tempfile.mkdtemp(prefix="factory-tests-")
os.environ["FACTORY_HOME"] = HOME
os.environ["FACTORY_METRICS_DIR"] = str(Path(HOME) / "metrics")
os.environ["FACTORY_TG_FIXTURE"] = str(Path(HOME) / "tg.jsonl")


def env(**extra) -> dict:
    """os.environ without the variables that point at a real product, plus `extra`."""
    return dict({k: v for k, v in os.environ.items() if k not in LEAKS}, **extra)
