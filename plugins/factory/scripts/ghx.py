#!/usr/bin/env python3
"""The one place the factory's scripts call the GitHub CLI (`gh`). Tests replace GitHub with the
FACTORY_GH_FIXTURE file; each module keeps its own fixture shapes, and reaches the real `gh` only through here."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path


def run(args: list[str], ok_codes: tuple = (0,), output_beats_exit_code: bool = False) -> str:
    """stdout of `gh <args>`. Raises RuntimeError on a failure exit code, unless the code is in ok_codes, or
    `output_beats_exit_code` and gh printed something (`gh pr checks` exits non-zero while checks fail)."""
    out = subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if out.returncode not in ok_codes and not (output_beats_exit_code and out.stdout.strip()):
        raise RuntimeError(out.stderr.strip()[:300] or f"gh {' '.join(args)} failed ({out.returncode})")
    return out.stdout


def json_out(args: list[str]):
    return json.loads(run(args) or "[]")


def issue(repo: str, number: int, fields: str = "number,title,body,labels,state") -> dict:
    """One issue. In tests: the fixture's `issues` pool."""
    if os.environ.get("FACTORY_GH_FIXTURE"):
        fx = json.loads(Path(os.environ["FACTORY_GH_FIXTURE"]).read_text(encoding="utf-8"))
        pool = {k.lower(): v for k, v in fx.get("issues", {}).items()}.get(repo.lower(), [])
        for i in pool:
            if int(i.get("number", 0)) == int(number):
                return i
        raise RuntimeError(f"{repo}#{number} not found")
    return json_out(["issue", "view", str(number), "--repo", repo, "--json", fields])
