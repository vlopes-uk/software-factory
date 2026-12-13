#!/usr/bin/env python3
"""The FE visual check: screens a task names, their wireframes, the screenshot folder and the local dev server.
Run through the gate.

  bash scripts/gate screens serve <web worktree> <port>   start the web app's dev server (with MSW mocks) detached,
                                                          wait until it answers; prints SCREENS SERVING <url>
  bash scripts/gate screens stop <port>                   stop that server and its child processes
  bash scripts/gate screens dir <web|web-qa> <n>          create and print the screenshot folder

Screenshots live in <product repo>/.factory-screens/ (a folder that ignores itself in git); the hook lets the browser
write nowhere else. No tokens: the agent calls these instead of managing processes itself.
"""
from __future__ import annotations

import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import gate

SCREEN_RE = re.compile(r"\bSCR-\d+\b", re.I)
DIR = ".factory-screens"
BASE_PORT, PORTS = 5300, 400
WAIT_S = 90


def screens_in(text: str) -> list[str]:
    seen: list[str] = []
    for m in SCREEN_RE.finditer(text or ""):
        s = m.group(0).upper()
        if s not in seen:
            seen.append(s)
    return seen


def wireframes(ids: list[str], cr: str | None = None) -> dict[str, Path | None]:
    """The wireframe file for each screen: the change request's own first, then main's."""
    dirs = []
    if cr:
        c = (gate.load().get("changes") or {}).get(cr)
        if c:
            dirs.append(gate.CHANGES / c["folder"] / "03-design" / "wireframes")
    dirs.append(gate.DOCS / "03-design" / "wireframes")
    files = [f for d in dirs if d.is_dir() for f in sorted(d.glob("*.html"))]
    return {i: next((f for f in files if re.search(rf"(?i)\b{re.escape(i)}\b", f.stem)), None) for i in ids}


def port_for(n: int) -> int:
    return BASE_PORT + n % PORTS


def shots_dir(name: str) -> Path:
    root = gate.ROOT / DIR
    root.mkdir(parents=True, exist_ok=True)
    ign = root / ".gitignore"
    if not ign.exists():
        ign.write_text("# screenshots from the factory's visual check; never committed\n*\n", encoding="utf-8")
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    return d


def answers(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def pid_file(port: int) -> Path:
    return gate.ROOT / DIR / f"server-{port}.json"


def serve(worktree: str, port: int) -> None:
    wt = Path(worktree).expanduser().resolve()
    if not (wt / "package.json").is_file():
        print(f"SCREENS FAILED: {wt} has no package.json (pass the web worktree)")
        return
    if answers(port):
        print(f"SCREENS BUSY: port {port} is in use. Stop it with `gate screens stop {port}`, or use port {port + 1}.")
        return
    shots_dir("")
    log = gate.ROOT / DIR / f"server-{port}.log"
    env = dict(os.environ, VITE_API_MOCKS="1", BROWSER="none")
    cmd = ["npm.cmd" if os.name == "nt" else "npm", "run", "dev", "--", "--port", str(port), "--strictPort",
           "--host", "127.0.0.1"]
    flags = (0x00000008 | 0x00000200) if os.name == "nt" else 0  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    with open(log, "w", encoding="utf-8") as out:
        p = subprocess.Popen(cmd, cwd=str(wt), env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                             creationflags=flags, start_new_session=os.name != "nt")
    pid_file(port).write_text(json.dumps({"pid": p.pid, "worktree": str(wt)}), encoding="utf-8")
    deadline = time.monotonic() + WAIT_S
    while time.monotonic() < deadline:
        if answers(port):
            print(f"SCREENS SERVING http://127.0.0.1:{port}/ (pid {p.pid}; stop it with `gate screens stop {port}`)")
            return
        if p.poll() is not None:
            break
        time.sleep(1)
    tail = log.read_text(encoding="utf-8", errors="replace").splitlines()[-15:]
    stop(port, quiet=True)
    print(f"SCREENS FAILED: the dev server didn't answer on port {port} within {WAIT_S}s. Last log lines:")
    for line in tail:
        print("  " + line)


def stop(port: int, quiet: bool = False) -> None:
    f = pid_file(port)
    try:
        pid = int(json.loads(f.read_text(encoding="utf-8"))["pid"])
    except (OSError, ValueError, KeyError):
        if not quiet:
            print(f"SCREENS: no server of ours on port {port}")
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
        else:
            os.killpg(pid, signal.SIGTERM)
    except (OSError, ProcessLookupError):
        pass
    f.unlink(missing_ok=True)
    if not quiet:
        print(f"SCREENS STOPPED: port {port}")


def cmd(args: list[str]) -> None:
    sub = args[0] if args else ""
    try:
        if sub == "serve" and len(args) == 3:
            serve(args[1], int(args[2]))
        elif sub == "stop" and len(args) == 2:
            stop(int(args[1]))
        elif sub == "dir" and len(args) == 3 and args[1] in ("web", "web-qa"):
            print(f"SCREENS DIR {shots_dir(f'{args[1]}-{int(args[2])}')}")
        else:
            print(__doc__)
            sys.exit(2)
    except ValueError:
        print(__doc__)
        sys.exit(2)


if __name__ == "__main__":
    cmd(sys.argv[1:])
