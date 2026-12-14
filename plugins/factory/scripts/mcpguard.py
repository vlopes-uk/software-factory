#!/usr/bin/env python3
"""Which MCP tools agents may use in a factory product repo (called by hooks/protect_state.py).

The plugin's own servers (.mcp.json):
  playwright  a headless browser, only for the app on localhost and the wireframes in the product repo; screenshots
              only under .factory-screens/. Playwright MCP is not a security boundary by itself, so this hook is.
  mslearn     Microsoft Learn docs (read-only)
  context7    library docs (read-only)
Any other MCP server is refused, so no MCP tool can get around the factory's rules (a GitHub server's merge tool, for
example). The human can allow more servers by name in .factory/config.json: "mcp": {"allow": ["<server>", ...]}.
"""
from __future__ import annotations

from pathlib import Path
from urllib.parse import unquote, urlparse

PLUGIN_PREFIX = "plugin_factory_"
DOCS_SERVERS = ("mslearn", "context7")
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1", "[::1]")
SCREENS_DIR = ".factory-screens"


def parse(tool: str) -> tuple[str, str, bool]:
    """mcp__plugin_factory_playwright__browser_navigate -> ('playwright', 'browser_navigate', True)."""
    name = tool[len("mcp__"):] if tool.startswith("mcp__") else tool
    server, _, t = name.partition("__")
    ours = server.startswith(PLUGIN_PREFIX)
    return (server[len(PLUGIN_PREFIX):] if ours else server), t, ours


def strings_under(obj, keys: tuple[str, ...]) -> list[str]:
    """Every string value whose key is one of keys, at any depth."""
    out: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in keys and isinstance(v, str):
                out.append(v)
            else:
                out += strings_under(v, keys)
    elif isinstance(obj, list):
        for v in obj:
            out += strings_under(v, keys)
    return out


def inside(path: Path, root: Path) -> bool:
    try:
        path, root = path.resolve(), root.resolve()
    except (OSError, RuntimeError):
        return False
    return path == root or root in path.parents


def url_ok(url: str, root: Path) -> bool:
    u = urlparse(url.strip())
    if url.strip() in ("about:blank", ""):
        return True
    if u.scheme in ("http", "https"):
        host = (u.hostname or "").lower()
        return host in LOCAL_HOSTS or host.endswith(".localhost")
    if u.scheme == "file":
        p = unquote(u.path)
        if len(p) > 2 and p[0] == "/" and p[2] == ":":  # file:///C:/Code/... on Windows
            p = p[1:]
        return inside(Path(p), root)
    return False


def file_ok(name: str, root: Path) -> bool:
    p = Path(name.replace("\\", "/"))
    if ".." in p.parts:
        return False
    target = p if p.is_absolute() else root / p
    return inside(target, root / SCREENS_DIR)


def check(tool: str, inp: dict, root: Path, allow: list[str] | None = None) -> str | None:
    """None when the call may go ahead, otherwise the reason to block it."""
    server, t, ours = parse(tool)
    allow = [a.lower() for a in (allow or [])]
    if server.lower() in allow:
        return None
    if server == "playwright":
        bad = [u for u in strings_under(inp, ("url",)) if not url_ok(u, root)]
        if bad:
            return (f"Blocked: the factory's browser only opens the app on localhost and files in the product repo "
                    f"(not {bad[0][:80]}). Use the docs servers or WebFetch for anything else.")
        bad = [f for f in strings_under(inp, ("filename", "path")) if not file_ok(f, root)]
        if bad:
            return (f"Blocked: browser files go only under {SCREENS_DIR}/ in the product repo (not {bad[0][:80]}). "
                    "Pass the filename your prompt gives, for example "
                    f"{SCREENS_DIR}/web-12/SCR-03-empty-390.png.")
        return None
    if ours and server in DOCS_SERVERS:
        return None
    return (f"Blocked: the MCP server '{server}' isn't one of the factory's (playwright, mslearn, context7). In a "
            "factory product repo other MCP tools could get around its rules; GitHub work goes through `gh` and the "
            "gate. Ask the user to add it to .factory/config.json under \"mcp\": {\"allow\": [...]} if they want it.")
